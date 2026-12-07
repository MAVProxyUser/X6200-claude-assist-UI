"""The web configurator, Wavelog's live link, the remote and TCI: the features an earlier test covered only in part
(2026-11-28, the coverage report's partly covered web, wavelog, remote and tci rows), each confirmed whole here from the
radio's own answers: its web API (port 80, its own name as Host), its pages in headless Chromium (a page's dialogs read
and answered, its WebSocket texts recorded), the remote (the bench's sessions and raw connections with the bench's
keys), TCI clients from this computer, its files and logs over SSH, a stand-in Wavelog and a stand-in DX cluster on this
computer, and pictures of the screen only where nothing else can tell (the pairing code, page I's METHOD).

What each test changes it puts back: settings through the web API or the remote's cfg as found, files kept aside first
(oa.file_kept, or /mnt/bench_backups for the ones that hold keys) and put back byte for byte, test entries (CW
messages, memories, bands' modes, cluster servers, favourites, SSH keys, gallery pictures, QSOs) taken out again, the
owner's Wavelog, Zello, SVXConnect and own-names files restored whole. A GUI restart is planned (said on the console)
and one SSH command (orch_cov_apps.gui_restart, or this module's own where the bench's sessions are away meanwhile).
Nothing transmits but the tests whose role says TX (FT8's timeline, TCI's browser key), each through the bench's gates
at 0.1 W into the cable; the TUNE refusals are pressed with nothing armed (the Sentry's receive-only hold on). Test
calls are Q<digit>TST, test names under example.org, test addresses from the documentation ranges. The firmware is
installed, rolled back or a certificate requested only at the owner's word (owner files named in each test). Every
test ends with both radios on the Sentry's page A on the last frequency (home_both).

SPDX-License-Identifier: LGPL-2.1-or-later
"""
import contextlib
import hashlib
import io
import json
import os
import re
import secrets
import socket
import struct
import subprocess
import tarfile
import tempfile
import threading
import time
import urllib.parse
import zipfile
import zlib
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer

import bench
from bench import Refused
import orch_cov_apps as oa
import orch_cov_w_network as nw

H = None                        # the running orch module (orch.py: orch_cov_p_web.H = sys.modules[__name__])
HERE = os.path.dirname(os.path.abspath(__file__))
CATCH = (Refused, OSError, subprocess.SubprocessError, ValueError, KeyError, TypeError, IndexError)
F_HOME = 14200000               # the bench's voice frequency, USB


def _both(o):
    return [(H.A, o.r[H.A]), (H.B, o.r[H.B])]


_web, _msg, _short, _ip = nw._web, nw._msg, nw._short, nw._ip


def _get(r, path, timeout=20):
    """GET path's JSON (or text); Refused unless 200"""
    st, d = _web(r, path, timeout=timeout)
    if st != 200:
        raise Refused(f"{r.name}: GET {path}: {st} {_short(d, 140)}")
    return d


def _call(r, path, body=None, method="POST", want=200, host=None, timeout=30):
    """A change sent as the page sends it (JSON); (status, answer); Refused when want is given and not met"""
    st, d = _web(r, path, method, body if body is not None else {}, timeout=timeout, host=host)
    if want is not None and st != want:
        raise Refused(f"{r.name}: {method} {path} {_short(body, 80)}: {st} {_msg(d)[:160]} (wanted {want})")
    return st, d


def _multipart(fields=None, files=()):
    """A multipart/form-data body: fields {name: text}, files [(field, filename, bytes, type)]; (body, its type)"""
    b = "----bench" + secrets.token_hex(12)
    out = io.BytesIO()
    for k, v in (fields or {}).items():
        out.write(f"--{b}\r\nContent-Disposition: form-data; name=\"{k}\"\r\n\r\n{v}\r\n".encode())
    for field, name, data, ctype in files:
        out.write(f"--{b}\r\nContent-Disposition: form-data; name=\"{field}\"; filename=\"{name}\"\r\n"
                  f"Content-Type: {ctype}\r\n\r\n".encode())
        out.write(data)
        out.write(b"\r\n")
    out.write(f"--{b}--\r\n".encode())
    return out.getvalue(), f"multipart/form-data; boundary={b}"


def _upload(r, path, filename, data, ctype="application/octet-stream", fields=None, timeout=120):
    body, ct = _multipart(fields, [("file", filename, data, ctype)])
    return _web(r, path, "POST", raw=body, ctype=ct, timeout=timeout)


def _form(r, path, fields, timeout=60, binary=True):
    """A form's POST (application/x-www-form-urlencoded, fields a list of pairs), as a page's hidden form sends it"""
    return _web(r, path, "POST", raw=urllib.parse.urlencode(fields).encode(),
                ctype="application/x-www-form-urlencoded", timeout=timeout, binary=binary)


def _py(r, code, timeout=60):
    """A Python snippet run on the radio (its own python3), its output"""
    import base64
    b64 = base64.b64encode(code.encode()).decode()
    return oa.ssh(r, f"python3 -c \"import base64;exec(base64.b64decode('{b64}'))\"", timeout)


PARAMS_PY = ("import sqlite3,json\nc=sqlite3.connect('file:/mnt/params.db?mode=ro',uri=True)\n"
             "print(json.dumps({str(n): v for n, v in c.execute('SELECT name, val FROM params')}))\n")


def _params(r):
    """params.db's settings as the GUI last wrote them (every ~3 s: wait bench.DB_SETTLE_S after a change)"""
    return json.loads(_py(r, PARAMS_PY).strip().splitlines()[-1])


def _md5(r, path):
    out = oa.ssh(r, f"md5sum {path} 2>/dev/null; true").split()
    return out[0] if out else None


def _scp_to(r, local, remote):
    subprocess.run(["scp", "-4", "-q", "-o", "BatchMode=yes", local, f"root@{r.host}:{remote}"], check=True,
                   capture_output=True, timeout=120)


def _put_bytes(r, remote, data):
    """data written to the radio's file remote (by scp from a temporary file here)"""
    fd, tmp = tempfile.mkstemp(prefix="bench_web_")
    try:
        with os.fdopen(fd, "wb") as f:
            f.write(data)
        _scp_to(r, tmp, remote)
    finally:
        os.remove(tmp)


def _until(what, cond, secs, every=0.5):
    return nw._until_true(what, cond, secs, every)


# Files that hold the bench's own sessions or the owner's keys: kept on the DATA partition (a power cut keeps them),
# never in /tmp, and put back byte for byte
KEEP_MNT = r"""
f={f}; d=/mnt/bench_backups/orch_cov_p_web; b=$d/$(echo {f} | tr / _)
mkdir -p $d
if [ "$1" = save ]; then if [ -e $f ]; then cp -p $f $b && echo saved; else rm -f $b; echo none; fi
else if [ -e $b ]; then cmp -s $f $b && echo same || {{ cp -p $b $f && echo restored; }}; rm -f $b; sync
     else rm -f $f; echo removed; fi; fi
"""


@contextlib.contextmanager
def _kept(r, *paths):
    """r's files kept in /mnt/bench_backups (or noted absent), put back byte for byte after (made here: removed)"""
    for p in paths:
        oa.ssh(r, "set -- save\n" + KEEP_MNT.format(f=p))
    try:
        yield
    finally:
        for p in paths:
            try:
                oa.ssh(r, "set -- back\n" + KEEP_MNT.format(f=p))
            except (Refused, OSError, subprocess.SubprocessError):
                pass


@contextlib.contextmanager
def _saved(r, *paths):
    """r's files kept in /mnt/bench_backups (or noted absent) and NOT put back here: the caller puts them back with
    KEEP_MNT's 'back' inside its own GUI restart (a file the GUI writes as it ends, put back while it is stopped)"""
    for p in paths:
        oa.ssh(r, "set -- save\n" + KEEP_MNT.format(f=p))
    yield


def _ev(o, text, kind="conf"):
    o.st.ev(text, kind)


# ---- headless Chromium: the page's received texts and binary frames too ----

# Every WebSocket's received text (its first 6000 characters, the first 600 of them) and the first bytes of its binary
# frames, in window.__rx and window.__bin: what the page's link got from the radio
RX_JS = r"""
(() => {
  if (window.__rx) return;
  window.__rx = []; window.__bin = [];
  const W = window.WebSocket;
  function R(url, p) {
    const ws = p === undefined ? new W(url) : new W(url, p);
    ws.addEventListener('message', function (e) {
      if (typeof e.data === 'string') { if (window.__rx.length < 600) window.__rx.push([Date.now(), String(url), e.data.slice(0, 6000)]); }
      else if (e.data instanceof ArrayBuffer) { if (window.__bin.length < 400) window.__bin.push([Date.now(), String(url), Array.from(new Uint8Array(e.data, 0, Math.min(8, e.data.byteLength))), e.data.byteLength]); }
      else if (window.__bin.length < 400) window.__bin.push([Date.now(), String(url), [], e.data.size || 0]);
    });
    return ws;
  }
  R.prototype = W.prototype;
  R.CONNECTING = 0; R.OPEN = 1; R.CLOSING = 2; R.CLOSED = 3;
  window.WebSocket = R;
})();
"""


def _page(r, path, kind="rx", extra_js=(), token=True, viewport=None, drop=None):
    """nw._page with RX_JS: (page, context)"""
    return nw._page(r, path, kind=kind, mic=False, extra_js=(RX_JS,) + tuple(extra_js), token=token,
                    viewport=viewport, drop=drop)


def _dialogs(page, accept=True, prompt=None):
    """Every dialog the page opens (confirm, alert) recorded and answered (accepted, or dismissed); the list"""
    seen = []

    def on(d):
        seen.append(d.message)
        try:
            if accept:
                d.accept(prompt) if prompt is not None else d.accept()
            else:
                d.dismiss()
        except Exception:  # noqa: BLE001  (a dialog already gone)
            pass
    page.on("dialog", on)
    return seen


def _rx(page):
    return page.evaluate("window.__rx ? window.__rx.slice() : []")


def _bin(page):
    return page.evaluate("window.__bin ? window.__bin.slice() : []")


_wait_page, _text = nw._wait_page, nw._text


def _status_text(page, sel, secs, pat):
    """Until the element sel's text matches pat (a regex): the text; Refused at secs"""
    rx = re.compile(pat, re.I)
    return _wait_page(page, f"{sel} like {pat!r}", f"(() => {{ const e = document.querySelector({json.dumps(sel)}); "
                      f"const t = e ? e.innerText : ''; return new RegExp({json.dumps(rx.pattern)}, 'i').test(t) "
                      f"? t : ''; }})()", secs)


# ==== Display > Boot picture: the upload, its card, Default (boot-picture-upload) ====

def _chunk(kind, data):
    return struct.pack(">I", len(data)) + kind + data + struct.pack(">I", zlib.crc32(kind + data) & 0xffffffff)


def _png(w=800, h=480, colour=2, interlace=0, chunks=(), rgb=(20, 60, 120), tag=None):
    """A PNG made here byte by byte (the chunks given placed before IDAT): RGB 8-bit, or a palette's index 0 for
    colour 3; tag: a tEXt chunk of its own, so no two tests' pictures are alike"""
    ihdr = struct.pack(">IIBBBBB", w, h, 8, colour, 0, 0, interlace)
    row = b"\0" + (bytes(w) if colour == 3 else bytes(rgb) * w)
    body = b"".join(_chunk(k, d) for k, d in chunks)
    if tag:
        body += _chunk(b"tEXt", b"Comment\0" + tag.encode())
    return (b"\x89PNG\r\n\x1a\n" + _chunk(b"IHDR", ihdr) + body + _chunk(b"IDAT", zlib.compress(row * h, 9))
            + _chunk(b"IEND", b""))


def _fmt_size(n):
    """apps.py fmt_size"""
    return f"{n / 1048576:.1f} MB" if n >= 1048576 else f"{max(n // 1024, 1)} kB" if n else "0 kB"


def _boot_state(r):
    d = _get(r, "/api/boot_picture")
    if not isinstance(d, dict) or "own" not in d:
        raise Refused(f"{r.name}: GET /api/boot_picture answered {_short(d, 100)}")
    return d


def _backup_members(r, parts):
    """The Backup download of parts: {member name: its bytes}"""
    st, data = _web(r, "/api/backup/download?parts=" + ",".join(parts), binary=True, timeout=120)
    if st != 200:
        raise Refused(f"{r.name}: the Backup of {parts}: {st} {data[:120]!r}")
    out = {}
    with tarfile.open(fileobj=io.BytesIO(data), mode="r:*") as tf:
        for m in tf.getmembers():
            if m.isfile():
                out[m.name] = tf.extractfile(m).read()
    return out


def _backup_parts(r):
    """The Backup's parts the radio has now (GET /api/backup: part -> summary), but WiFi (its passwords) and voice"""
    parts = _get(r, "/api/backup").get("parts") or {}
    return [p for p in parts if p not in ("wifi", "voice")]


def t_boot_picture(o):
    """On each radio (its own boot picture kept aside and put back after): a test PNG of 800x480 chosen on the Display
    page's Boot picture card in headless Chromium and Upload pressed: 'Saved', the card says the radio starts with it
    with its size and date; GET /api/boot_picture says the same (own, its size as the page counts it, today's date, no
    error); /mnt/bootlogo.png is those bytes (md5) on the card's DATA partition (vfat, mmcblk0p3, which updates leave);
    /api/boot_picture/png serves it; the Backup lists it ('your own') and its download carries bootlogo.png byte for
    byte; Default on the card (its question answered): the file gone, the card back on the built-in logo; the API's
    DELETE with none there answers own false"""
    res = {}
    try:
        for n, r in _both(o):
            out = res[n] = {}
            png = _png(tag=f"bench boot picture {n} {secrets.token_hex(6)}")
            md5 = hashlib.md5(png).hexdigest()
            tmpd = tempfile.mkdtemp(prefix="bench_boot_")
            local = os.path.join(tmpd, "bench_boot.png")
            with open(local, "wb") as f:
                f.write(png)
            try:
                with oa.file_kept(r, "/mnt/bootlogo.png"):
                    with o.step(f"{n}: the card's Upload of an 800x480 PNG: Saved, its size and date") as s:
                        with _page(r, "/display") as (page, _):
                            seen = _dialogs(page)
                            _wait_page(page, "the Boot picture card", "document.querySelector('#bp_now') && "
                                       "document.querySelector('#bp_now').innerText.length > 0", 15)
                            page.set_input_files("#bp_file", local)
                            page.click("#bp_upload")
                            said = _status_text(page, "#bp_status", 30, r"Saved|fail|refus|not|error")
                            now = _text(page, "#bp_now")
                            out["card"] = {"status": said.strip(), "now": now}
                            if not said.strip().startswith("Saved"):
                                raise Refused(f"{n}: Upload said {said.strip()!r}")
                            st = _boot_state(r)
                            out["api"] = st
                            day = oa.ssh(r, "date +%Y-%m-%d").strip()
                            if not (st.get("own") and not st.get("error") and st.get("size") == _fmt_size(len(png))
                                    and str(st.get("date", "")).startswith(day)):
                                raise Refused(f"{n}: GET /api/boot_picture after the upload: {st} (size "
                                              f"{_fmt_size(len(png))} on {day} wanted)")
                            if "starts with your picture" not in now or st["size"] not in now or st["date"] not in now:
                                raise Refused(f"{n}: the card says {now!r}")
                            s.confirm(f"{said.strip()!r}; {now!r}")
                            with o.step(f"{n}: /mnt/bootlogo.png those bytes on the DATA partition; served; in the "
                                        f"Backup") as s2:
                                got = _md5(r, "/mnt/bootlogo.png")
                                mounts = oa.ssh(r, "grep ' /mnt ' /proc/mounts")
                                st2, served = _web(r, "/api/boot_picture/png", binary=True)
                                parts = _get(r, "/api/backup").get("parts")
                                bp = json.dumps(parts)
                                members = _backup_members(r, ["bootpic"])
                                out.update(md5=got == md5, data_partition=bool(re.search(r"^/dev/mmcblk0p3 /mnt vfat ",
                                                                                         mounts, re.M)),
                                           served=st2 == 200 and served == png,
                                           backup_listed="your own" in bp,
                                           backup_bytes=members.get("bootlogo.png") == png)
                                bad = [k for k in ("md5", "data_partition", "served", "backup_listed", "backup_bytes")
                                       if not out[k]]
                                if bad:
                                    raise Refused(f"{n}: after the upload not so: {bad} (backup parts {_short(parts, 160)})")
                                s2.confirm("md5 alike, vfat mmcblk0p3, served, 'your own' in the Backup, its bytes "
                                           "in the download")
                            with o.step(f"{n}: Default on the card: the file gone, the built-in logo") as s3:
                                page.click("#bp_default")
                                said = _status_text(page, "#bp_status", 20, r"Removed|fail|error")
                                now = _text(page, "#bp_now")
                                gone = not oa.ssh(r, "ls /mnt/bootlogo.png 2>/dev/null; true").strip()
                                st = _boot_state(r)
                                out["default"] = {"status": said.strip(), "now": now, "question": seen[-1:],
                                                  "gone": gone, "api": st}
                                if not (said.strip().startswith("Removed") and gone and not st.get("own")
                                        and "built-in logo" in now and seen):
                                    raise Refused(f"{n}: Default: {out['default']}")
                                s3.confirm(f"asked {seen[-1][:50]!r}; {said.strip()!r}; file gone")
                    with o.step(f"{n}: DELETE with none there: own false") as s:
                        st, d = _call(r, "/api/boot_picture", method="DELETE")
                        if not isinstance(d, dict) or d.get("own") is not False:
                            raise Refused(f"{n}: DELETE answered {_short(d, 100)}")
                        s.confirm("own false")
            finally:
                try:
                    os.remove(local)
                    os.rmdir(tmpd)
                except OSError:
                    pass
            out["put_back"] = _md5(r, "/mnt/bootlogo.png") or "none (as found)"
        return True, f"boot picture uploaded, shown, backed up and removed on both: {res}", res
    except CATCH as e:
        return False, str(e), res
    finally:
        oa.home_both(o)


# ==== The card's refusals (boot-picture-validation) ====

def _bad_pictures():
    """[(what, bytes, a word its refusal must hold, the status wanted)]: each shape the card refuses"""
    ok = _png(tag="bench")
    damaged = bytearray(ok)
    i = ok.index(b"IDAT") + 12
    damaged[i] ^= 0x55                              # a byte of the picture data: IDAT's checksum no longer holds
    ztxt = [(b"zTXt", b"Comment\0\0" + zlib.compress(b"bench " * 50)) for _ in range(5)]
    iccp = [(b"iCCP", b"bench\0\0" + zlib.compress(b"\0" * 400)) for _ in range(5)]
    return [
        ("1024x600", _png(1024, 600), "1024x600 pixels", 400),
        ("not a PNG", b"GIF89a" + bytes(200), "Not a PNG", 400),
        ("damaged", bytes(damaged), "damaged", 400),
        ("cut short", ok[:len(ok) // 2], "cut short", 400),
        ("interlaced", _png(interlace=1), "interlaced", 400),
        ("palette with transparency", _png(colour=3, chunks=[(b"PLTE", bytes([0, 0, 0, 255, 255, 255])),
                                                             (b"tRNS", bytes([0]))]), "transparency", 400),
        ("large text chunks", _png(chunks=ztxt), "embedded text", 400),
        ("colour profiles", _png(chunks=iccp), "colour-profile", 400),
        ("over 2 MB", b"\x89PNG\r\n\x1a\n" + os.urandom(2 * 1024 * 1024 + 70000), "2 MB", 413),
    ]


def t_boot_picture_refused(o):
    """On each radio (its own picture kept aside, put back after): each shape the card refuses, POSTed as the page
    does, answered with its reason and nothing kept (1024x600 'The picture is 1024x600 pixels: the radio needs
    800x480', not a PNG, a damaged checksum, cut short, interlaced, a palette with transparency, five zTXt chunks,
    five iCCP chunks, over 2 MB 413); the 1024x600 one on the card in Chromium: its reason in the status line; then a
    1024x600 PNG copied by hand to /mnt/bootlogo.png: GET /api/boot_picture says own with that reason, and the card
    says the radio can't show it and starts with the built-in logo"""
    res = {}
    try:
        for n, r in _both(o):
            out = res[n] = {}
            with oa.file_kept(r, "/mnt/bootlogo.png"):
                oa.ssh(r, "rm -f /mnt/bootlogo.png")
                with o.step(f"{n}: nine bad pictures POSTed: each refused with its reason, nothing kept") as s:
                    for what, data, word, want in _bad_pictures():
                        st, d = _upload(r, "/api/boot_picture", "bench.png", data, "image/png")
                        out[what] = (st, _msg(d)[:90])
                        if st != want or word.lower() not in _msg(d).lower():
                            raise Refused(f"{n}: {what}: {st} {_msg(d)[:120]!r} (wanted {want} with {word!r})")
                    left = oa.ssh(r, "ls /mnt/bootlogo.png 2>/dev/null; true").strip()
                    if left:
                        raise Refused(f"{n}: a refused picture was kept: {left}")
                    s.confirm("; ".join(f"{k} {v[0]}" for k, v in out.items()))
                with o.step(f"{n}: the 1024x600 one on the card: its reason in the status line") as s:
                    big = _png(1024, 600)
                    tmpd = tempfile.mkdtemp(prefix="bench_boot_")
                    local = os.path.join(tmpd, "big.png")
                    with open(local, "wb") as f:
                        f.write(big)
                    try:
                        with _page(r, "/display") as (page, _):
                            _wait_page(page, "the Boot picture card", "document.querySelector('#bp_now') && "
                                       "document.querySelector('#bp_now').innerText.length > 0", 15)
                            page.set_input_files("#bp_file", local)
                            page.click("#bp_upload")
                            said = _status_text(page, "#bp_status", 30, r"1024x600|Saved|fail")
                        out["card"] = said.strip()
                        if "1024x600" not in said or "800x480" not in said:
                            raise Refused(f"{n}: the card said {said.strip()!r}")
                        s.confirm(said.strip()[:100])
                        with o.step(f"{n}: a 1024x600 PNG copied by hand to /mnt/bootlogo.png: reported") as s2:
                            _put_bytes(r, "/mnt/bootlogo.png", big)
                            st = _boot_state(r)
                            with _page(r, "/display") as (page, _):
                                now = _wait_page(page, "the card's line", "(() => { const e = document.querySelector("
                                                 "'#bp_now'); return e && e.innerText.indexOf('pixels') >= 0 ? "
                                                 "e.innerText : ''; })()", 15)
                            out["by_hand"] = {"api": st, "card": now}
                            if not (st.get("own") and "1024x600" in str(st.get("error"))
                                    and "can't show it" in now and "built-in logo" in now):
                                raise Refused(f"{n}: a hand-copied 1024x600 picture: {out['by_hand']}")
                            s2.confirm(f"{st.get('error')!r}; the card: {now[:90]!r}")
                    finally:
                        os.remove(local)
                        os.rmdir(tmpd)
        return True, f"every bad picture refused with its reason on both, a hand-copied one reported: {res}", res
    except CATCH as e:
        return False, str(e), res
    finally:
        oa.home_both(o)


# ==== System > Network: the radio's other names, the Ethernet and WiFi addresses (own-names-list, web-network-page) ====

TEST_NAME = "q9tst-shack.example.org"           # a whole name under example.org (RFC 2606): no one's
TEST_NAME2 = "q9tst-proxy.example.org"
OTHER_SITE = "q9tst-evil.example.net"            # a name the radio does not have


def t_own_names(o):
    """On each radio (/mnt/own_names.conf kept aside, put back after): System > Network's page served with its cards;
    GET /api/hostname (the radio's name), /api/network (the USB Ethernet's state, DHCP or static), /api/network/wifi
    (each saved WiFi network with DHCP or its own address), /api/own_names (the names it has: name.local and the
    network's, the listed ones, at most 8); Other names: POST of a whole name by the radio's own name saves it
    (own_names.conf has it, GET lists it, the page's 'Its own names now' shows it); a POST sent with that name as Host
    then works (a page opened by an own name changes the list); one sent with another site's name as Host is refused
    403 and says where to add a name; a wildcard, a single word, a public suffix, an address and nine names are each
    refused 400 with the reason and change nothing; the list put back"""
    res = {}
    try:
        for n, r in _both(o):
            out = res[n] = {}
            with oa.file_kept(r, "/mnt/own_names.conf"):
                with o.step(f"{n}: the Network page and its APIs: name, Ethernet, saved WiFi networks, own names") as s:
                    st, html = _web(r, "/network")
                    hn = _get(r, "/api/hostname")
                    eth = _get(r, "/api/network")
                    wifi = _get(r, "/api/network/wifi")
                    own = _get(r, "/api/own_names")
                    nets = wifi.get("nets") if isinstance(wifi, dict) else None
                    name = str(hn.get("name", "")).lower()
                    out.update(page=st, name_ok=r.host.lower().startswith(name + ".") or r.host.lower() == name,
                               eth_keys=sorted(eth)[:12] if isinstance(eth, dict) else eth,
                               wifi_nets=len(nets or []), own_names=own.get("names"), listed0=own.get("listed"),
                               max=own.get("max"), host_ok=own.get("host_ok"))
                    bad = []
                    if st != 200 or not all(w in str(html) for w in ("Other names", "Saved network")):
                        bad.append(f"page {st}")
                    if not out["name_ok"]:
                        bad.append(f"hostname {name!r} is not the bench's {r.host!r}")
                    if not isinstance(eth, dict) or "dhcp" not in eth:
                        bad.append(f"/api/network {_short(eth, 80)}")
                    if not nets or not all(isinstance(x.get("dhcp"), bool) and (x["dhcp"] or x.get("ip"))
                                           for x in nets):
                        bad.append(f"saved WiFi networks: {len(nets or [])}, each with DHCP or an address wanted")
                    if own.get("max") != 8 or f"{name}.local" not in (own.get("names") or []) or not own.get("host_ok"):
                        bad.append(f"/api/own_names {_short({k: own.get(k) for k in ('names', 'max', 'host_ok')}, 120)}")
                    if bad:
                        raise Refused(f"{n}: {bad}")
                    s.confirm(f"{name}; Ethernet dhcp {eth.get('dhcp')}; {len(nets)} saved WiFi networks; own names "
                              f"{own.get('names')}")
                with o.step(f"{n}: {TEST_NAME} added by the radio's own name: saved, listed, shown on the page") as s:
                    _call(r, "/api/own_names", {"names": [TEST_NAME]})
                    conf = oa.ssh(r, "cat /mnt/own_names.conf 2>/dev/null; true")
                    listed = _get(r, "/api/own_names").get("listed")
                    with _page(r, "/network") as (page, _):
                        shown = _wait_page(page, "Its own names now", "(() => { const e = document.querySelector("
                                           f"'#ownnow'); return e && e.innerText.indexOf({json.dumps(TEST_NAME)}) >= 0 ? "
                                           "e.innerText : ''; })()", 15)
                    out["added"] = {"conf": conf.split(), "listed": listed}
                    if TEST_NAME not in conf.split() or listed != [TEST_NAME]:
                        raise Refused(f"{n}: after the POST the file holds {conf.split()}, GET lists {listed}")
                    s.confirm(f"listed {listed}; the page: {shown[:80]!r}")
                with o.step(f"{n}: a POST with Host {TEST_NAME} works; with Host {OTHER_SITE} refused 403") as s:
                    st, d = _call(r, "/api/own_names", {"names": [TEST_NAME, TEST_NAME2]}, host=TEST_NAME, want=None)
                    st2, d2 = _call(r, "/api/own_names", {"names": [TEST_NAME, OTHER_SITE]}, host=OTHER_SITE,
                                    want=None)
                    listed = _get(r, "/api/own_names").get("listed")
                    out["by_name"] = {"own": st, "other": (st2, _msg(d2)[:120]), "listed": listed}
                    if st != 200 or listed != [TEST_NAME, TEST_NAME2]:
                        raise Refused(f"{n}: the POST by {TEST_NAME}: {st} {_msg(d)[:100]!r}, listed {listed}")
                    if st2 != 403 or "Other names" not in _msg(d2):
                        raise Refused(f"{n}: the POST by {OTHER_SITE}: {st2} {_msg(d2)[:120]!r} (403 naming Other "
                                      "names wanted)")
                    s.confirm(f"own name {st}, listed {listed}; other site {st2}")
                with o.step(f"{n}: a wildcard, a single word, a public suffix, an address, nine names: each 400") as s:
                    addr = "192.0.2." + str(7)          # RFC 5737's TEST-NET-1: no machine's
                    cases = {"wildcard": (["*.example.org"], "wildcard"), "single word": (["nl"], "whole name"),
                             "public suffix": (["co.uk"], "whole name"), "address": ([addr], "address"),
                             "nine names": ([f"q9tst-{i}.example.org" for i in range(9)], "Up to 8")}
                    before = _md5(r, "/mnt/own_names.conf")
                    for what, (names, word) in cases.items():
                        st, d = _call(r, "/api/own_names", {"names": names}, want=None)
                        out[what] = (st, _msg(d)[:80])
                        if st != 400 or word.lower() not in _msg(d).lower():
                            raise Refused(f"{n}: {what} {names[:2]}: {st} {_msg(d)[:120]!r} (400 with {word!r} wanted)")
                    if _md5(r, "/mnt/own_names.conf") != before:
                        raise Refused(f"{n}: a refused list changed own_names.conf")
                    s.confirm("; ".join(f"{k} {out[k][0]}" for k in cases))
            out["put_back"] = _get(r, "/api/own_names").get("listed")
        return True, f"the Network page's names and addresses on both, Other names saved, used and refused: {res}", res
    except CATCH as e:
        return False, str(e), res
    finally:
        oa.home_both(o)


# ==== FT8's timeline in the remote's state (ft8-timeline-state) ====

def t_ft8_timeline(o, s, l):
    """FT8 on both on 14.074 (test calls, Auto on both, 0.1 W, the cable's gates): S calls CQ; its 'ft8 {...}' lines
    come once a second while it waits for its slot, 'in' counting down to it (each line's 'in' less by about the time
    since the one before), 'slot' 15000, 'rep' the sends left of the CQ, one less after each CQ (two CQs sent before
    L answers); then L answers that CQ and the apps finish the QSO: 'qso' set while it runs, both log it ('logged'
    the other's call, 'logged_s' its age, from 0), and the lines go on once a second with logged_s counting up. The
    test QSO taken out of both logs after"""
    import suite_air_b as ab
    S, L = o.r[s], o.r[l]
    cs, cl = H.TEST_CALLS[s], H.TEST_CALLS[l]
    dial = 14074000
    rows, stop, res = [], threading.Event(), {}

    def sample():
        last = {}
        while not stop.is_set():
            for nm, rr in ((s, S), (l, L)):
                st = dict(rr.ft8 or {})
                if st and st != last.get(nm):
                    last[nm] = st
                    rows.append((time.time(), nm, st))
            time.sleep(0.05)

    def of(nm, since, until=None):
        return [(t, st) for t, n_, st in list(rows) if n_ == nm and t >= since and (until is None or t <= until)]

    def ons(r, since):
        return [t for t, on in list(r.tx_hist) if on and t >= since]

    def offs(r, since):
        return [t for t, on in list(r.tx_hist) if not on and t >= since]

    th = threading.Thread(target=sample, daemon=True)
    bench.chain_gate(o.c, "radios")
    watch = None
    try:
        with o.step("both on their test calls, the FT8 app open on both on 14.074, Auto on both"):
            H.ft8_both(o, dial)
            for r in (S, L):
                bench.radio_tx_gate(r, o.c, H.W)
                bench.listener_gate(r)
                if not r.ft8.get("auto"):
                    r.send("ft8 auto")
                    r.wait("Auto on", lambda r=r: r.ft8.get("auto"), 5)
        th.start()
        o.roles = {s: "TX", l: "TX"}
        watch = bench.Watch([S, L], o.c, w=H.W, label=f"ft8 timeline {s}")
        t0 = time.time()
        with o.step(f"{s} calls CQ: 'in' counts down once a second to its slot, slot 15000; 'rep' one less after "
                    f"each of two CQs") as st_:
            bench.tx_log({"who": s, "f": dial, "w": S.pwr(), "what": "orch: ft8 timeline CQ"})
            S.send("ft8 cq")
            S.wait("its first CQ", lambda: watch.why or ons(S, t0), 40)
            first = ons(S, t0)[0] if ons(S, t0) else None
            S.wait("the end of its first CQ", lambda: watch.why or offs(S, first or t0), bench.MAX_KEY_S + 2)
            end1 = offs(S, first)[0]
            time.sleep(1.5)
            rep1 = S.ft8.get("rep")
            S.wait("its second CQ", lambda: watch.why or [t for t in ons(S, end1)], 40)
            second = ons(S, end1)[0]
            S.wait("the end of its second CQ", lambda: watch.why or offs(S, second), bench.MAX_KEY_S + 2)
            offs(S, second)
            time.sleep(1.5)
            rep2 = S.ft8.get("rep")
            if watch.why:
                raise Refused(watch.why)
            # the countdown before the first CQ may be short (a CQ asked inside its own slot goes at once): the one
            # between the two CQs (the other station's slot, ~15 s) is judged too, the longer of the two
            win_a = [(t, x) for t, x in of(s, t0, first) if x.get("in", -1) >= 0 and x.get("tx")]
            win_b = [(t, x) for t, x in of(s, end1 + 0.5, second) if x.get("in", -1) >= 0 and x.get("tx")]
            wait1 = win_b if len(win_b) > len(win_a) else win_a
            rep0 = next((x.get("rep") for t, x in of(s, t0, end1) if x.get("rep")), None)
            gaps = [round(b[0] - a[0], 2) for a, b in zip(wait1, wait1[1:])]
            drops = [(a[1]["in"] - b[1]["in"]) - (b[0] - a[0]) * 1000 for a, b in zip(wait1, wait1[1:])]
            slots = {x.get("slot") for t, x in of(s, t0)}
            res["cq"] = {"lines_waiting": len(wait1), "gaps_s": gaps[:12], "in_first": [x["in"] for _, x in wait1[:6]],
                         "slot": sorted(slots), "rep": [rep0, rep1, rep2]}
            bad = []
            if len(wait1) < 3:
                bad.append(f"only {len(wait1)} lines with a countdown before its first CQ")
            if gaps and max(gaps) > 1.6:
                bad.append(f"lines {max(gaps)} s apart while counting down (once a second wanted)")
            if drops and max(abs(d) for d in drops) > 500:
                bad.append(f"'in' fell unlike the clock between lines (off by up to {max(abs(d) for d in drops):.0f} ms)")
            if slots != {15000}:
                bad.append(f"slot {sorted(slots)}")
            if not (isinstance(rep0, int) and rep0 >= 3 and rep1 == rep0 - 1 and rep2 == rep0 - 2):
                bad.append(f"rep {rep0} -> {rep1} -> {rep2} over two CQs (one less each wanted)")
            if bad:
                raise Refused(f"{s}: {bad}")
            st_.confirm(f"{len(wait1)} lines ~1 s apart, 'in' {res['cq']['in_first'][:4]}..., slot 15000, rep "
                        f"{rep0} -> {rep1} -> {rep2}")
        with o.step(f"{l} answers the CQ; the apps finish the QSO; both log it, logged_s counting each second") as st_:
            nl = 0
            cq = next((x for x in reversed(L.rows) if ab.calls_are(x, "CQ", cs)), None)
            if not cq:
                L.wait(f"{s}'s CQ decoded", lambda: any(ab.calls_are(x, "CQ", cs) for x in L.rows[nl:]), 40)
                cq = next(x for x in reversed(L.rows) if ab.calls_are(x, "CQ", cs))
            t1 = time.time()
            bench.tx_log({"who": l, "f": dial, "w": L.pwr(), "what": "orch: ft8 timeline reply"})
            L.send(f"ft8 reply {cq['id']}")

            def logged(r, call):
                age = r.ft8.get("logged_s")
                return r.ft8.get("logged") == call and age is not None and 0 <= age <= time.time() - t1 + 2
            L.wait("both logged", lambda: watch.why or (logged(S, cl) and logged(L, cs)), 180)
            if watch.why:
                raise Refused(watch.why)
            t_log = time.time()
            time.sleep(4.5)                 # the apps still armed (the age ticks only then), nothing queued
            for r in (S, L):
                r.send("ft8 stop")
            qso_seen = any(x.get("qso") for t, x in of(s, t1)) and any(x.get("qso") for t, x in of(l, t1))
            after = {}
            for nm, call in ((s, cl), (l, cs)):
                ln = [(t, x) for t, x in of(nm, t_log - 1) if x.get("logged") == call and x.get("logged_s", -1) >= 0]
                g = [round(b[0] - a[0], 2) for a, b in zip(ln, ln[1:])]
                d = [b[1]["logged_s"] - a[1]["logged_s"] for a, b in zip(ln, ln[1:])]
                after[nm] = {"lines": len(ln), "gaps": g[:6], "logged_s": [x["logged_s"] for _, x in ln[:6]],
                             "steps": d[:6]}
            res["qso"] = {"qso_seen": qso_seen, "after": after, "secs": round(t_log - t1)}
            bad = [f"{nm}: {a}" for nm, a in after.items()
                   if a["lines"] < 3 or (a["gaps"] and max(a["gaps"]) > 1.6) or any(x not in (0, 1, 2) for x in a["steps"])
                   or sum(a["steps"]) < 2]
            if not qso_seen:
                bad.append("'qso' never set while the QSO ran")
            if bad:
                raise Refused(f"after the log: {bad}")
            st_.confirm(f"logged on both {res['qso']['secs']} s after the reply; logged_s {after[s]['logged_s'][:4]} "
                        f"once a second")
        return True, f"{s}'s FT8 timeline: {res}", res
    except CATCH as e:
        return False, str(e), res
    finally:
        stop.set()
        for r in (S, L):
            r.send("ft8 stop")
        t2 = time.time()
        while time.time() - t2 < 20 and (S.tx or L.tx):
            time.sleep(0.2)
        if watch is not None:
            watch.close()
        for r in (S, L):
            if r.ft8.get("auto"):
                r.send("ft8 auto")
            r.send("ft8 close")
        o.roles = {H.A: "RX", H.B: "RX"}
        try:
            o.apps_closed(dial, 3)
        except CATCH as e:
            _ev(o, f"the FT8 apps not closed alike: {e}", "bad")
        for r in (S, L):
            try:
                bench.clean_log(r.host)
            except (Refused, OSError) as e:
                _ev(o, f"{r.name}: the test QSO not taken out of its log: {e}", "bad")
        oa.home_both(o)


# ==== TUNE refused as PTT is (panel-ext-tune-refused) ====

F_CB = 27185000                 # CB 19: a frequency the radio does not transmit on (nothing armed throughout)


def _texts_since(c, secs, pat):
    """The first text of the raw client c matching pat (a regex) within secs, or None"""
    rx = re.compile(pat)
    return nw._until(c, lambda t: bool(rx.search(t)), secs)


def t_tune_refused(o):
    """On each radio on the Sentry's page A, nothing armed (the receive-only hold on): TUNE ('tune 1 N', the Panel's
    press) refused as the PTT is, and nothing tuned: from a view-only connection 'err view only'; from a session
    without TX holding control 'err this session may not transmit'; from a session while another holds control 'err
    controlled by ...: take control first'; on 27.185 MHz from the bench's own session 'err tune: no TX on 27.185 MHz:
    outside the amateur bands'; 'tune 1' without its number 'err tune 1 HOLD: reload the page'. Both on 14.200
    again after"""
    import orch_tx_rules as tr
    res = {}
    toks = bench.load_json(os.path.join(bench.STATE, "tokens.json"), {})
    try:
        with o.step("both on the Sentry's A on 14.200 USB, nothing armed") as s:
            oa.page_both(o, "A")
            tr._both_on(o, F_HOME)
            tr._off_air(o)
            s.confirm("rxo 1 on both")
        for n, r in _both(o):
            out = res[n] = {}
            rx_tok = (toks.get(n) or {}).get("rx")
            if not rx_tok:
                raise Refused(f"{n}: no no-TX bench session in tokens.json")
            t0 = time.time()
            hold = int(time.time()) % 100000 + 10
            with o.step(f"{n}: view only, no TX with control, control elsewhere: each refused, nothing tuned") as s:
                v = nw._raw(r.host)
                try:
                    v.send(f"tune 1 {hold}")
                    out["view"] = _texts_since(v, 3, r"^err ")
                finally:
                    v.send("tune 0")
                    v.close()
                c = nw._raw(r.host, rx_tok)
                o.changing += 1
                try:
                    role = nw._role(c)
                    if not role or not role.startswith("role operate 0"):
                        raise Refused(f"{n}: the no-TX session's role {role!r}")
                    r.take_control()
                    time.sleep(0.5)
                    c.send(f"tune 1 {hold + 1}")
                    out["elsewhere"] = _texts_since(c, 3, r"^err ")
                    c.send("control take")
                    _texts_since(c, 3, r"^ctl .* 1$")
                    c.send(f"tune 1 {hold + 2}")
                    out["no_tx"] = _texts_since(c, 3, r"^err ")
                    c.send("tune 0")
                finally:
                    c.close()
                    r.take_control()
                    o.changing -= 1
                went = [t for t, on in list(r.tx_hist) if on and t >= t0] or r.state.get("tune")
                bad = []
                if not (out["view"] or "").startswith("err view only"):
                    bad.append(f"view only: {out['view']!r}")
                if not re.match(r"err controlled by .*take control first", out["elsewhere"] or ""):
                    bad.append(f"control elsewhere: {out['elsewhere']!r}")
                if out["no_tx"] != "err this session may not transmit":
                    bad.append(f"no TX: {out['no_tx']!r}")
                if went:
                    r.stop()
                    raise Refused(f"{n} WENT ON THE AIR or tuned on a refused TUNE")
                if bad:
                    raise Refused(f"{n}: {bad}")
                s.confirm(f"{out['view']!r}; {out['elsewhere']!r}; {out['no_tx']!r}")
        with o.step("both on 27.185 MHz alike: TUNE from the bench's session refused for the band on each") as s:
            tr._both_on(o, F_CB)
            tr._off_air(o)
            for n, r in _both(o):
                res[n]["band"] = tr.press(o, r, "tune", F_CB, tr.OFF_BAND)
            s.confirm(res[H.A]["band"])
        with o.step("both on 14.200 again: 'tune 1' with no number refused on each, reload the page") as s:
            tr._both_on(o, F_HOME)
            tr._off_air(o)
            for n, r in _both(o):
                n0, t0 = len(r.errs), time.time()
                r.send("tune 1")
                while time.time() - t0 < tr.PRESS_S and tr.OLD_PAGE_TUNE not in r.errs[n0:]:
                    time.sleep(0.05)
                r.send("tune 0")
                if r.state.get("tune") or [t for t, on in list(r.tx_hist) if on and t >= t0]:
                    r.stop()
                    raise Refused(f"{n} WENT ON THE AIR on 'tune 1' with no number")
                if tr.OLD_PAGE_TUNE not in r.errs[n0:]:
                    raise Refused(f"{n}: 'tune 1' with no number: {r.errs[n0:][-3:]}")
                res[n]["no_number"] = tr.OLD_PAGE_TUNE
            s.confirm(tr.OLD_PAGE_TUNE)
        return True, f"TUNE refused on both as the PTT is, nothing tuned: {res}", res
    except CATCH as e:
        return False, str(e), res
    finally:
        try:
            tr._both_on(o, F_HOME)
        except CATCH:
            pass
        oa.home_both(o)


# ==== The Panel's FT8 AUTO and HOLD (panel-ft8-auto-hold) ====

def t_ft8_auto_hold(o):
    """On each radio with its FT8 app open (TX off, Auto off), the Panel page in Chromium with the bench's TX session
    and control: its FT8 tab's AUTO pressed: the radio's FT8 Auto on (its state's auto), pressed again: off; HOLD the
    same (hold); the page's buttons follow; the radio never keyed. The app closed after"""
    res = {}
    dial = 14074000
    try:
        with o.step("the FT8 app open on both on 14.074, Auto off"):
            H.ft8_both(o, dial)
        for n, r in _both(o):
            out = res[n] = {}
            t0 = time.time()
            a0, h0 = int(r.ft8.get("auto") or 0), int(r.ft8.get("hold") or 0)
            with o.step(f"{n}: the Panel's AUTO and HOLD, each pressed twice: the app's switch on and off again") as s:
                with _page(r, "/panel#ft8", kind="tx") as (page, _):
                    nw._in_control(page)
                    _wait_page(page, "the FT8 tab", "document.querySelector('.tabs button[data-tab=\"ft8\"]')"
                               ".getAttribute('aria-selected') === 'true'", 10)
                    for btn, key, v0 in (("#ft-auto", "auto", a0), ("#ft-hold", "hold", h0)):
                        seen = []
                        for want in (1 - v0, v0):
                            page.click(btn)
                            r.wait(f"FT8 {key} {want}", lambda k=key, w=want: int(r.ft8.get(k) or 0) == w, 6)
                            cls = page.evaluate(f"document.querySelector({json.dumps(btn)}).className")
                            seen.append((want, cls))
                            time.sleep(0.6)
                        out[key] = seen
                went = [t for t, on in list(r.tx_hist) if on and t >= t0]
                if went or r.ft8.get("sending"):
                    r.stop()
                    raise Refused(f"{n} KEYED while AUTO/HOLD were pressed")
                if int(r.ft8.get("auto") or 0) != a0 or int(r.ft8.get("hold") or 0) != h0:
                    raise Refused(f"{n}: auto/hold not back as found ({r.ft8.get('auto')}, {r.ft8.get('hold')})")
                s.confirm(f"auto {out['auto']}, hold {out['hold']}; nothing keyed")
            r.take_control()
        return True, f"the Panel's FT8 AUTO and HOLD worked the apps on both, nothing keyed: {res}", res
    except CATCH as e:
        return False, str(e), res
    finally:
        for r in o.r.values():
            try:
                r.take_control()
                r.send("ft8 close")
            except (Refused, OSError):
                pass
        try:
            o.apps_closed(dial, 3)
        except CATCH:
            pass
        oa.home_both(o)


# ==== The Panel page and its tabs, its WebSocket (panel-page-served, web-panel-page) ====

PANEL_TABS = ("ft8", "cw", "log", "keys", "screen")


def t_panel_tabs(o):
    """On each radio: GET /panel 200 with the Panel's HTML (its six tabs); in Chromium /panel#ft8, #cw, #log, #keys,
    #screen each open on that tab (its button selected, its pane shown); the page's WebSocket gets the radio's
    'hello', 'state {...}' with the frequency the radio is on, and spectrum frames (binary, 0xFFFF first)"""
    res = {}
    try:
        for n, r in _both(o):
            out = res[n] = {}
            with o.step(f"{n}: GET /panel: the Panel's HTML") as s:
                st, html = _web(r, "/panel")
                tabs = re.findall(r'data-tab="(\w+)"', str(html))
                out["get"] = (st, tabs)
                if st != 200 or not all(t in tabs for t in PANEL_TABS + ("spots",)):
                    raise Refused(f"{n}: GET /panel {st}, tabs {tabs}")
                s.confirm(f"200, tabs {tabs}")
            with o.step(f"{n}: /panel#TAB opens on each tab; the socket's hello, state and spectrum frames") as s:
                with _page(r, "/panel") as (page, ctx):
                    hello = _wait_page(page, "the radio's hello and state", "(() => { const x = window.__rx || []; "
                                       "return x.some(r => r[2].startsWith('hello ')) && x.some(r => r[2].startsWith("
                                       "'state {')) ? x.length : 0; })()", 15)
                    time.sleep(2.0)
                    rx, bins = _rx(page), _bin(page)
                    state = next((json.loads(t[6:]) for _, _, t in reversed(rx) if t.startswith("state {")
                                  and t.endswith("}")), {})
                    spec = [b for b in bins if b[2][:2] == [0xFF, 0xFF]]
                    out.update(texts=hello, spectrum_frames=len(spec), state_freq=state.get("freq"))
                    for tab in PANEL_TABS:
                        p2 = ctx.new_page()
                        try:
                            p2.goto(f"http://{r.host}/panel#{tab}", wait_until="domcontentloaded", timeout=25000)
                            out[tab] = _wait_page(p2, f"the {tab} tab", f"(() => {{ const b = document.querySelector("
                                                  f"'.tabs button[data-tab=\"{tab}\"]'); const p = document."
                                                  f"getElementById('tab-{tab}'); return b && p && b.getAttribute("
                                                  f"'aria-selected') === 'true' && p.classList.contains('cur'); }})()",
                                                  10)
                        finally:
                            p2.close()
                if not spec:
                    raise Refused(f"{n}: no spectrum frames (0xFFFF) on the Panel's socket in 2 s ({len(bins)} binary)")
                if state.get("freq") and abs(int(state["freq"]) - int(r.state.get("freq") or 0)) > 10:
                    raise Refused(f"{n}: the page's state says {state.get('freq')}, the radio {r.state.get('freq')}")
                if not state:
                    raise Refused(f"{n}: no whole 'state {{...}}' text on the Panel's socket")
                s.confirm(f"tabs {', '.join(PANEL_TABS)} each open; state freq {state.get('freq')}, {len(spec)} "
                          f"spectrum frames")
        return True, f"the Panel served, its tabs by #, its socket's state and spectrum on both: {res}", res
    except CATCH as e:
        return False, str(e), res
    finally:
        oa.home_both(o)


# ==== The Screen page (screen-page-served, web-screen-page) ====

def _frames(c, secs):
    """The raw client c's binary frames in secs: [(len, first bytes)]"""
    n0 = c.binary
    time.sleep(secs)
    fr = list(c.frames)[-max(0, c.binary - n0):] if c.binary > n0 else []
    return [(ln, data) for _, ln, data in fr]


def t_screen_page(o):
    """On each radio: GET /remote 200 with the Screen page (its canvas, the keys); in Chromium its socket gets 'hello'
    and the radio's screen as frames (binary: 800x480 and a sequence, then JPEG); the same through https and its
    wss /ws/remote (the radio's own certificate taken); a raw connection to port 50002 with 'screen 1' gets JPEG
    frames (ff d8 after the 8-byte header), with 'panel 1' the state and spectrum frames (0xFFFF), and over wss
    /ws/remote the same"""
    from remote_ws import Remote
    res = {}
    try:
        for n, r in _both(o):
            out = res[n] = {}
            with o.step(f"{n}: GET /remote: the Screen page") as s:
                st, html = _web(r, "/remote")
                out["get"] = st
                canvas = 'id="cv"' in str(html)
                if st != 200 or not canvas:
                    raise Refused(f"{n}: GET /remote {st} (its canvas there: {canvas})")
                s.confirm("200 with its canvas")
            for https in (False, True):
                with o.step(f"{n}: the Screen page by {'https (wss /ws/remote)' if https else 'http (port 50002)'}: "
                            f"hello and the screen's frames") as s:
                    with nw._page(r, "/remote", mic=False, https=https, extra_js=(RX_JS,)) as (page, _):
                        _wait_page(page, "the radio's hello", "(window.__rx || []).some(r => r[2].startsWith('hello '))",
                                   15)
                        _wait_page(page, "screen frames", "(window.__bin || []).filter(b => b[3] > 1000).length >= 3", 15)
                        bins = _bin(page)
                    shots = [b for b in bins if b[3] > 1000 and len(b[2]) >= 4]
                    w, h = (shots[0][2][0] | shots[0][2][1] << 8, shots[0][2][2] | shots[0][2][3] << 8) if shots else (0, 0)
                    urls = sorted({b[1].split("?")[0] for b in bins})
                    out["https" if https else "http"] = {"frames": len(shots), "size": (w, h), "urls": urls}
                    if (w, h) not in ((800, 480), (480, 800)):
                        raise Refused(f"{n}: the page's frames are {w}x{h}")
                    if https and not any("/ws/remote" in u and u.startswith("wss://") for u in urls):
                        raise Refused(f"{n}: the https page's frames came over {urls}, not wss /ws/remote")
                    s.confirm(f"{len(shots)} frames {w}x{h} over {urls}")
            with o.step(f"{n}: raw: 'screen 1' JPEG frames; 'panel 1' state and spectrum; the same over wss") as s:
                for label, kw in (("ws 50002", {"port": 50002}), ("wss /ws/remote", {"port": 443, "path": "/ws/remote",
                                                                                      "tls": True})):
                    c = Remote(r.host, timeout=8, **kw)
                    try:
                        c.send("screen 1")
                        fr = _frames(c, 3.0)
                        jpeg = [x for x in fr if len(x[1]) > 10 and x[1][8:10] == b"\xff\xd8"]
                        c.send("screen 0")
                        c.send("panel 1")
                        st = nw._until(c, lambda t: t.startswith("state {"), 6)
                        fr2 = _frames(c, 2.0)
                        spec = [x for x in fr2 if x[1][:2] == b"\xff\xff"]
                    finally:
                        c.close()
                    out[label] = {"jpeg": len(jpeg), "state": bool(st), "spectrum": len(spec)}
                    if not jpeg or not st or not spec:
                        raise Refused(f"{n}: {label}: {out[label]}")
                s.confirm(f"{out['ws 50002']}; {out['wss /ws/remote']}")
        return True, f"the Screen page and its socket's frames and state on both: {res}", res
    except CATCH as e:
        return False, str(e), res
    finally:
        oa.home_both(o)


# ==== Settings > General > BROWSER REMOTE: on, off, its port, who is watching (remote-server-switch) ====

def _listening(r, port):
    try:
        socket.create_connection((_ip(r), port), 3).close()
        return True
    except OSError:
        return False


def _watching(o, r, n):
    """Settings > General's BROWSER REMOTE row walked to with the MFK (the remote's focus? read at each detent): its
    pill ('1 viewer', 'viewers') and the viewer's address (this computer's) where the focus or the picture shows it"""
    import orch_cov_w_system as osys
    me = nw._mac_ip(r)
    osys._settings(o, r, "General")
    seen, found = [], None
    for k in range(70):
        f = oa.focus(r)
        # a switch's or a slider's row has no text: focus? names it in "row" (its label, 11-29)
        txt = " ".join(str(f.get(k) or "") for k in ("row", "text")).strip()
        seen.append(f"{f.get('kind')}:{txt[:40]}")
        if re.search(r"BROWSER REMOTE|remote, port|viewer", txt, re.I) or me in txt:
            found = txt
            break
        oa.turn(r, "mfk", 1, osys.SET, rest=0.35)
    if found is None:
        raise Refused(f"{n}: no BROWSER REMOTE row in Settings > General in 70 detents (read {seen[-6:]})")
    p = oa.shot(o, r, "Settings General BROWSER REMOTE")
    pic = oa.ocr(p, psm=11) + "\n" + oa.ocr(p, psm=6, stretch=True)
    return {"focus": found[:160], "viewer": bool(re.search(r"viewer", found + pic, re.I)),
            "address": me in found or nw._addr_seen(me, pic)}


def t_remote_switch(o):
    """On each radio (/mnt/remote.conf kept aside, put back after): GET /api/remote answers enabled and the port (50002
    in /mnt/remote.conf, as the file says); a port of 80, 70000 and an enabled that is no true/false refused 400, the
    file unchanged; Settings > General's BROWSER REMOTE row shows who is watching (its viewer pill and this
    computer's address); POST enabled false: port 50002 refuses connections (a WebSocket's too) within 6 s; enabled
    true: it takes them again and a new connection gets 'hello' (the bench's session connected again: planned)"""
    import orch_cable as oc
    import orch_cov_w_system as osys
    from remote_ws import Remote
    res = {}
    try:
        for n, r in _both(o):
            out = res[n] = {}
            with oa.file_kept(r, "/mnt/remote.conf"):
                with o.step(f"{n}: GET /api/remote as /mnt/remote.conf; bad values refused 400, the file unchanged") as s:
                    rem = _get(r, "/api/remote")
                    conf = oa.ssh(r, "cat /mnt/remote.conf 2>/dev/null; true")
                    port = int(rem.get("port") or 0)
                    out["api"] = {k: rem.get(k) for k in ("enabled", "port", "tci_enabled", "tci_port")}
                    if rem.get("enabled") is not True or not port or (conf and f"port={port}" not in conf):
                        raise Refused(f"{n}: GET /api/remote {out['api']}, the file {conf.split()}")
                    before = _md5(r, "/mnt/remote.conf")
                    bad = {}
                    for body in ({"port": 80}, {"port": 70000}, {"enabled": "no"}):
                        st, d = _call(r, "/api/remote", body, want=None)
                        bad[json.dumps(body)] = st
                    out["refused"] = bad
                    if any(v != 400 for v in bad.values()) or _md5(r, "/mnt/remote.conf") != before:
                        raise Refused(f"{n}: bad values answered {bad}, the file "
                                      f"{'unchanged' if _md5(r, '/mnt/remote.conf') == before else 'CHANGED'}")
                    s.confirm(f"{out['api']}; refused {bad}")
                with o.step(f"{n}: Settings > General > BROWSER REMOTE shows who is watching") as s:
                    try:
                        w = _watching(o, r, n)
                    finally:
                        osys._close_settings(r)
                    out["watching"] = w
                    if not (w["viewer"] and w["address"]):
                        raise Refused(f"{n}: BROWSER REMOTE's row: {w}")
                    s.confirm(f"{w['focus'][:80]!r}")
                o.st.ev(f"{n}: its browser remote off and on (planned)", "radio")
                o.planned[n] = "planned: the browser remote off and on"
                o.changing += 1
                try:
                    with o.step(f"{n}: enabled false: port {port} refuses connections; true: it takes them, hello") as s:
                        _call(r, "/api/remote", {"enabled": False, "port": port})
                        shut = None
                        t0 = time.time()
                        while time.time() - t0 < 6:
                            if not _listening(r, port):
                                shut = round(time.time() - t0, 1)
                                break
                            time.sleep(0.4)
                        ws_refused = False
                        try:
                            Remote(r.host, port, timeout=4).close()
                        except (OSError, ConnectionError, RuntimeError, ValueError):
                            ws_refused = True
                        _call(r, "/api/remote", {"enabled": True, "port": port})
                        back, hello = None, None
                        t0 = time.time()
                        while time.time() - t0 < 6:
                            if _listening(r, port):
                                back = round(time.time() - t0, 1)
                                break
                            time.sleep(0.4)
                        if back is not None:
                            c = Remote(r.host, port, timeout=6)
                            try:
                                hello = nw._until(c, lambda t: t.startswith("hello "), 5)
                            finally:
                                c.close()
                        out["off_on"] = {"closed_s": shut, "ws_refused": ws_refused, "open_s": back,
                                         "hello": (hello or "")[:40]}
                        if shut is None or not ws_refused or back is None or not hello:
                            raise Refused(f"{n}: off and on: {out['off_on']}")
                        s.confirm(str(out["off_on"]))
                finally:
                    time.sleep(2.5)         # the GUI reads its file each 2 s
                    if not _listening(r, port):
                        _call(r, "/api/remote", {"enabled": True, "port": port}, want=None)
                        time.sleep(4)
                    oc._reconnect(o, n, "the remote on again")
                    r.take_control()
                    o.changing -= 1
                    o.planned.pop(n, None)
        return True, f"the browser remote's switch, port and viewers on both: {res}", res
    except CATCH as e:
        return False, str(e), res
    finally:
        oa.home_both(o)


# ==== The first browser paired is the admin (role-admin-first) ====

SESSIONS = ("/mnt/remote_sessions.conf", "/mnt/remote_sessions.conf.bak")


def _code_read(o, r, label):
    """The pairing code read off r's screen as orch_cov_radio reads it, but the picture taken over SSH alone: the
    bench's session is not paired while the sessions are away, so no banner is sent"""
    import orch_cov_radio as ocr_
    reads = []
    for k in range(6):
        p = bench.screenshot(r, f"{label}_{k + 1}_{r.name}")
        if p:
            with o.st.lock:
                if o.st.cur is not None:
                    o.st.tests[o.st.cur]["shots"].append({"t": time.time(), "label": f"{label} {k + 1}",
                                                          "paths": {r.name: p}})
        reads.append(ocr_.code_in_picture(p))
        if len(reads) >= 2 and reads[-1] and reads[-1] == reads[-2]:
            return reads[-1]
        time.sleep(0.6)
    return None


def _pair(o, r, n, name):
    """A new connection's 'pair?' and 'pair CODE NAME' with the code read off the screen: the radio's answer"""
    c = nw._raw(r.host)
    try:
        c.send("pair?")
        ans = nw._until(c, lambda t: t.startswith(("pairing code shown", "err pairing")), 6)
        if not ans or not ans.startswith("pairing code shown"):
            raise Refused(f"{n}: 'pair?' answered {ans!r}")
        time.sleep(1.0)
        code = _code_read(o, r, f"pair code for {name}")
        if not code:
            raise Refused(f"{n}: no six-digit code read on the screen after 'pair?'")
        c.send(f"pair {code} {name}")
        got = nw._until(c, lambda t: t.startswith(("paired ", "err ")), 6)
        return got or ""
    finally:
        c.close()


def _gui_cycle(o, n, why, between):
    """n's GUI stopped, between run, started (one SSH command, said as planned); its remote listening again. The
    bench's session is NOT connected again here: it may not be paired meanwhile"""
    r = o.r[n]
    o.st.ev(f"{n}: its GUI restarts ({why}, planned)", "radio")
    oa.ssh(r, f"/etc/init.d/S95gui stop >/dev/null 2>&1\n{between}\n/etc/init.d/S95gui start >/dev/null 2>&1", 150)
    t0 = time.time()
    while time.time() - t0 < 90 and not _listening(r, 50002):
        time.sleep(2)
    time.sleep(6)


def t_admin_first(o):
    """On each radio in turn, its paired browsers (remote_sessions.conf and its copy, the bench's sessions among them)
    kept in /mnt/bench_backups and away while its GUI restarts (planned, one command): with no browser paired, the
    first browser paired ('pair?', the code read off the screen, 'pair CODE NAME') is 'paired TOKEN admin 1', the
    second (31 s later: a new code at most every 30 s) 'paired TOKEN operate 1'; the file holds those two; then the
    files put back while the GUI restarts again and the bench's session connected again"""
    import orch_cable as oc
    res = {}
    try:
        for n, r in _both(o):
            out = res[n] = {}
            o.planned[n] = "planned: no browser paired for a minute (the admin-first test)"
            o.changing += 1
            try:
                with _saved(r, *SESSIONS):     # put back in the restart below, the GUI stopped
                    try:
                        with o.step(f"{n}: no browser paired (the files away, the GUI restarted): the first paired is "
                                    f"the admin, the second an operator") as s:
                            _gui_cycle(o, n, "every paired browser away", "rm -f " + " ".join(SESSIONS) + "; sync")
                            first = _pair(o, r, n, "Q1TST-first")
                            time.sleep(31)
                            second = _pair(o, r, n, "Q2TST-second")
                            lines = [x for x in oa.ssh(r, f"cat {SESSIONS[0]} 2>/dev/null; true").splitlines() if x]
                            f, sc = first.split(), second.split()
                            out.update(first=" ".join(f[:1] + ["TOKEN"] + f[2:]), second=" ".join(sc[:1] + ["TOKEN"] + sc[2:]),
                                       file_lines=len(lines))
                            if len(f) < 4 or f[0] != "paired" or f[2:4] != ["admin", "1"]:
                                raise Refused(f"{n}: the first browser: {out['first']!r} (paired TOKEN admin 1 wanted)")
                            if len(sc) < 4 or sc[0] != "paired" or sc[2:4] != ["operate", "1"]:
                                raise Refused(f"{n}: the second browser: {out['second']!r} (paired TOKEN operate 1 "
                                              f"wanted)")
                            if len(lines) != 2:
                                raise Refused(f"{n}: the sessions file holds {len(lines)} lines after two pairings")
                            s.confirm(f"{out['first']}; {out['second']}; 2 in the file")
                    finally:
                        pass
            finally:
                try:
                    # one command: stop, the sessions back (the GUI writes the file at every change), start
                    _gui_cycle(o, n, "the paired browsers put back",
                               "\n".join("set -- back\n" + KEEP_MNT.format(f=f) for f in SESSIONS))
                    with o.step(f"{n}: the paired browsers back: the bench's session connected again") as s:
                        oc._reconnect(o, n, "the paired browsers put back")
                        r.take_control()
                        s.confirm(f"role {r.role}")
                finally:
                    o.changing -= 1
                    o.planned.pop(n, None)
        return True, f"with no browser paired the first became the admin, the next an operator, on both: {res}", res
    except CATCH as e:
        return False, str(e), res
    finally:
        oa.home_both(o)


# ==== System > Update: a bundle file, the page, Check, Install, back (system-update-bundle-upload,
#      system-update-web-page, web-update-page) ====

UPDATE_OWNER = "owner_ok_update_install"


def _update_gate(what):
    if not os.path.exists(os.path.join(bench.STATE, UPDATE_OWNER)):
        raise Refused(f"needs the owner's word: {what} ({UPDATE_OWNER} not there)")


def _upd_status(r):
    return json.loads(oa.ssh(r, "x6100-update status").strip().splitlines()[-1])


def _job_wait(o, n, r, secs, what):
    """GET /api/update polled (the web server restarts with an install: its silence waited out) until its job is not
    running: its result. The GUI's restart said as planned"""
    o.planned[n] = f"planned: {what} (the update restarts the GUI)"
    t0, last = time.time(), None
    while time.time() - t0 < secs:
        st, d = _web(r, "/api/update", timeout=15)
        if st == 200 and isinstance(d, dict):
            job = d.get("job") or {}
            last = job
            if not job.get("running"):
                return job, d
        time.sleep(5)
    raise Refused(f"{n}: {what}: the job still running after {secs / 60:.0f} min ({last})")


def t_update_upload_refused(o):
    """On each radio: System > Update's page served (status, Check, Install, its tick boxes 'Also the kernel', 'Also
    U-Boot', 'Restart the radio after', the bundle upload); GET /api/update answers the updater's status and the job;
    an upload that is no .tar.gz refused 400 'Not an update bundle', one with no file 400; no job started, nothing
    left in /mnt/update"""
    res = {}
    try:
        for n, r in _both(o):
            out = res[n] = {}
            with o.step(f"{n}: the Update page and GET /api/update; a .txt and no file refused 400") as s:
                st, html = _web(r, "/update")
                words = ("Check", "Install", "Also the kernel", "Also U-Boot", "Restart the radio after")
                miss = [w for w in words if w not in str(html)]
                d = _get(r, "/api/update")
                before = oa.ssh(r, "ls /mnt/update 2>/dev/null; true").split()
                a, da = _upload(r, "/api/update/upload", "GoldCorpHF-bench-update.txt", b"not a bundle\n", "text/plain")
                body, ct = _multipart({"kernel": "0"}, [])
                b, db = _web(r, "/api/update/upload", "POST", raw=body, ctype=ct)
                after = oa.ssh(r, "ls /mnt/update 2>/dev/null; true").split()
                job = (_get(r, "/api/update").get("job") or {})
                out.update(page=st, missing=miss, status_keys=sorted(d)[:10], txt=(a, _msg(da)[:60]),
                           no_file=(b, _msg(db)[:60]), job=job)
                if st != 200 or miss or "running" not in d or "job" not in d:
                    raise Refused(f"{n}: the page {st} missing {miss}; GET /api/update {_short(d, 120)}")
                if a != 400 or "Not an update bundle" not in _msg(da) or b != 400 or job.get("running"):
                    raise Refused(f"{n}: a .txt {a} {_msg(da)!r}, no file {b} {_msg(db)!r}, job {job}")
                if set(after) - set(before):
                    raise Refused(f"{n}: the refused uploads left {sorted(set(after) - set(before))} in /mnt/update")
                s.confirm(f"page and status; .txt {a}, no file {b}; no job")
        return True, f"the Update page served and the bad uploads refused on both: {res}", res
    except CATCH as e:
        return False, str(e), res
    finally:
        oa.home_both(o)


def t_update_upload(o):
    """At the owner's word (owner_ok_update_install), on each radio: the bundle the updater kept (/mnt/update/
    bundle.tar.gz, its version by bundle-info) brought to this computer and uploaded on the Update page as a file
    GoldCorpHF-<model>-v<version>-update.tar.gz (no restart ticked), as for a radio without internet: the job
    starts, finishes 'ok', and x6100-update status names that version as running (or pending its confirm); the
    uploaded file removed after its install"""
    _update_gate("a bundle file uploaded and installed on each radio (the one it kept: the same or an older version)")
    res = {}
    try:
        for n, r in _both(o):
            out = res[n] = {}
            have = oa.ssh(r, "ls /mnt/update/bundle.tar.gz 2>/dev/null; true").strip()
            if not have:
                raise Refused(f"{n}: no kept bundle (/mnt/update/bundle.tar.gz) to upload")
            info = json.loads(oa.ssh(r, "x6100-update bundle-info /mnt/update/bundle.tar.gz", 180).strip()
                              .splitlines()[-1])
            ver = str(info.get("version") or "").lstrip("v")
            if not ver:
                raise Refused(f"{n}: bundle-info names no version: {_short(info, 120)}")
            tmpd = tempfile.mkdtemp(prefix="bench_bundle_")
            local = os.path.join(tmpd, f"GoldCorpHF-{n}-v{ver}-update.tar.gz")
            try:
                subprocess.run(["scp", "-4", "-q", "-o", "BatchMode=yes", f"root@{r.host}:/mnt/update/bundle.tar.gz",
                                local], check=True, capture_output=True, timeout=600)
                with open(local, "rb") as f:
                    data = f.read()
                with o.step(f"{n}: v{ver}'s bundle ({len(data) // 1048576} MB) uploaded as a file: the job runs and "
                            f"finishes ok") as s:
                    o.changing += 1
                    try:
                        body, ct = _multipart({"kernel": "0", "uboot": "0", "reboot": "0"},
                                              [("file", os.path.basename(local), data, "application/gzip")])
                        st, d = _web(r, "/api/update/upload", "POST", raw=body, ctype=ct, timeout=600)
                        if st != 200:
                            raise Refused(f"{n}: the upload answered {st} {_msg(d)[:120]}")
                        job, upd = _job_wait(o, n, r, 1800, f"v{ver} installed from a file")
                        time.sleep(20)
                        status = _upd_status(r)
                        left = oa.ssh(r, "ls /mnt/update/upload-* 2>/dev/null; true").split()
                    finally:
                        o.changing -= 1
                    pend = (status.get("pending") or {}).get("version") if isinstance(status.get("pending"), dict) \
                        else None
                    out.update(job=job, running=status.get("running"), pending=pend, left=left)
                    if not str(job.get("result", "")).startswith("ok") or ver not in (status.get("running"), pend):
                        raise Refused(f"{n}: the install: job {job}, status running {status.get('running')} pending "
                                      f"{pend} (v{ver} wanted)")
                    if left:
                        raise Refused(f"{n}: the uploaded bundle left in /mnt/update: {left}")
                    s.confirm(f"job {job.get('result')!r}; running {status.get('running')}, pending {pend}")
            finally:
                for p in (local,):
                    try:
                        os.remove(p)
                    except OSError:
                        pass
                os.rmdir(tmpd)
                o.planned.pop(n, None)
            import orch_cable as oc
            oc._reconnect(o, n, "after the bundle's install")
            r.take_control()
        return True, f"a bundle file installed from the Update page on both: {res}", res
    except CATCH as e:
        return False, str(e), res
    finally:
        oa.home_both(o)


def t_update_check(o):
    """On the owner's internet word, on each radio: System > Update's Check (GET /api/update/check) asks GitHub and
    names the newest release (its version, whether it is newer than the one running, the bundle for this model) and
    the repository the radio updates from (/usr/share/x6100/update-repo); the page in Chromium shows the status and,
    after Check, the release; nothing installed (the job idle, the running version unchanged)"""
    H.owner_gate("internet", "System > Update's Check asks GitHub for the newest release (nothing installed)")
    res = {}
    try:
        for n, r in _both(o):
            out = res[n] = {}
            with o.step(f"{n}: Check names the newest release and the repository; the page shows it") as s:
                run0 = _upd_status(r).get("running")
                c = _get(r, "/api/update/check", timeout=90)
                repo = oa.ssh(r, "cat /usr/share/x6100/update-repo 2>/dev/null; true").strip()
                with _page(r, "/update") as (page, _):
                    page.wait_for_timeout(2500)
                    btn = page.locator("button", has_text="Check")
                    if btn.count():
                        btn.first.click()
                    shown = _wait_page(page, "the release on the page", "(() => { const t = document.body.innerText; "
                                       f"return t.indexOf({json.dumps(str(c.get('latest') or '@@'))}) >= 0 ? "
                                       "t.length : 0; })()", 90)
                job = _get(r, "/api/update").get("job") or {}
                out.update(latest=c.get("latest"), newer=c.get("newer"), url=bool(c.get("url")), repo=c.get("repo"),
                           running=c.get("running"), page=bool(shown), job=job)
                if not c.get("latest") or c.get("repo") != repo or not c.get("url"):
                    raise Refused(f"{n}: Check answered {_short(c, 160)} (repo {repo} wanted, with a bundle)")
                if job.get("running") or _upd_status(r).get("running") != run0:
                    raise Refused(f"{n}: something was installed by a Check: job {job}")
                s.confirm(f"latest {c['latest']} (newer {c.get('newer')}) from {repo}; running {run0}")
        return True, f"Check named the newest release on both: {res}", res
    except CATCH as e:
        return False, str(e), res
    finally:
        oa.home_both(o)


def t_update_install(o):
    """On the owner's internet word and theirs to install (owner_ok_update_install), on each radio: the Update
    page's Install as it sends it (POST /api/update/upgrade, its form's kernel, uboot and reboot fields, none ticked)
    and Go back (POST /api/update/rollback): when a newer release is out, Install brings it (the job ok, the running
    version that release after the restart) and Go back the one before; when the radio runs the newest, Go back first
    (the version before) and Install brings the newest again. Either way it ends on the version it started on"""
    H.owner_gate("internet", "System > Update's Install downloads and installs the newest release")
    _update_gate("Install and Go back on each radio (it ends on the version it started on)")
    import orch_cable as oc
    res = {}
    try:
        for n, r in _both(o):
            out = res[n] = {}
            run0 = _upd_status(r).get("running")
            c = _get(r, "/api/update/check", timeout=90)
            order = (("upgrade", "/api/update/upgrade"), ("rollback", "/api/update/rollback")) if c.get("newer") \
                else (("rollback", "/api/update/rollback"), ("upgrade", "/api/update/upgrade"))
            out["start"] = {"running": run0, "latest": c.get("latest"), "order": [x[0] for x in order]}
            for what, path in order:
                with o.step(f"{n}: {what} from the page: the job ok, the version changed") as s:
                    o.changing += 1
                    try:
                        v0 = _upd_status(r).get("running")
                        st, d = _form(r, path, [("kernel", "0"), ("uboot", "0"), ("reboot", "0")], timeout=60,
                                      binary=False)
                        if st != 200:
                            raise Refused(f"{n}: {what} answered {st} {_msg(d)[:120]}")
                        job, _ = _job_wait(o, n, r, 2400, what)
                        time.sleep(25)
                        v1 = _upd_status(r).get("running")
                        oc._reconnect(o, n, f"after {what}")
                        r.take_control()
                    finally:
                        o.changing -= 1
                        o.planned.pop(n, None)
                    out[what] = {"job": job.get("result"), "from": v0, "to": v1}
                    if not str(job.get("result", "")).startswith("ok") or v1 == v0:
                        raise Refused(f"{n}: {what}: {out[what]}")
                    s.confirm(f"{v0} -> {v1} ({job.get('result')!r})")
            out["end"] = _upd_status(r).get("running")
            if out["end"] != run0:
                raise Refused(f"{n}: ends on {out['end']}, started on {run0}")
        return True, f"Install and Go back from the Update page on both, each back on its version: {res}", res
    except CATCH as e:
        return False, str(e), res
    finally:
        oa.home_both(o)


# ==== TCI's Always: kept, through restarts, sixteen at most (tci-ask-always) ====

TCI_ALLOWED = "/mnt/tci_allowed.conf"
TCI_FILES = ("/mnt/tci.conf", TCI_ALLOWED) + SESSIONS
TCI_UA = "Q9TST-bench-tci"                       # the client's name as the radio keeps it (its User-Agent)


def _tci(r, port, ua=TCI_UA):
    """A TCI client from this computer with its own User-Agent, after the server's 'ready;'"""
    from remote_ws import Remote
    c = Remote(r.host, port, timeout=5, headers={"User-Agent": ua})
    end = time.time() + 6
    while time.time() < end:
        t = c.recv(timeout=0.5)
        if t is not None and t.lower().startswith("ready"):
            break
    return c


def _trx(c, secs=3.0):
    return nw._until(c, lambda t: t.lower().startswith("trx:0,"), secs)


def _ask_always(r, n, c):
    """The client's start asked on the screen, Always chosen (one click left of No, the MFK pushed): the radio's
    answer to the start"""
    t0 = time.time()
    c.send("trx:0,true;")
    ans = _trx(c)
    r.wait("the question on the screen", lambda: r.state.get("ask") == 1, 5)
    r.send("knob mfk -1")
    time.sleep(0.5)
    bench.tap(r, "MFK")
    r.wait("the question closed", lambda: r.state.get("ask") == 0, 5)
    if any(on for t, on in list(r.tx_hist) if t >= t0):
        r.stop()
        raise Refused(f"{n} KEYED while it asked")
    return ans, t0


def _admin_line(token, name, now):
    return f"printf '%s\\t%s\\t2\\t0\\t%s\\t%s\\t-\\t0\\n' {token} {name} {now} {now} >> {SESSIONS[0]}"


def _tci_listed(r, admin):
    """The admin's 'sessions': the TCI clients allowed always ("tci":1)"""
    a = nw._raw(r.host, admin)
    try:
        role = nw._role(a)
        if not role or not role.startswith("role admin"):
            raise Refused(f"{r.name}: the test admin's role {role!r}")
        a.send("sessions")
        return [x for x in nw._sessions(a) if x.get("tci") == 1]
    finally:
        a.close()


def t_tci_always(o):
    """On each radio in turn, TCI's Ask before TX on (tci.conf, tci_allowed.conf and the paired browsers kept in
    /mnt/bench_backups, put back after with its GUI stopped): a client from this computer named Q9TST-bench-tci
    starts, the question comes, Always chosen: the radio says it may transmit from now on, tci_allowed.conf gets a
    line of four fields (this computer's address, the client's name, when allowed, last seen); the GUI restarted
    (planned) with a test admin session added: the admin's 'sessions' still lists this computer as allowed always;
    restarted again with sixteen other addresses (documentation ones) already kept: the next client's Always is
    'Allow once' with a note ('no room to keep it') and the file unchanged. Nothing keyed throughout"""
    import orch_cable as oc
    res = {}
    try:
        for n, r in _both(o):
            out = res[n] = {}
            conf = _get(r, "/api/tci")
            if not conf.get("enabled"):
                raise Refused(f"{n}: TCI is off ({conf})")
            port = int(conf.get("port", 50001))
            me = oa.ssh(r, "echo ${SSH_CLIENT%% *}").strip()
            if any(x.split("\t")[0] == me for x in oa.ssh(r, f"cat {TCI_ALLOWED} 2>/dev/null; true").splitlines()):
                raise Refused(f"{n}: this computer is allowed always there already: nothing to ask")
            admin, now = secrets.token_hex(16), int(time.time())
            o.changing += 1
            try:
                with _saved(r, *TCI_FILES):            # put back in the restart below, while its GUI is stopped
                    try:
                        with o.step(f"{n}: Ask before TX on; a client's start asked, Always: kept with four fields") as s:
                            oc.classic(r)
                            _call(r, "/api/tci", {"enabled": True, "port": port, "trust": conf.get("trust", "operate"),
                                                  "tx_confirm": True})
                            time.sleep(2.6)
                            c = _tci(r, port)
                            try:
                                ans, t0 = _ask_always(r, n, c)
                                said = oa.wait_msg(r, t0, r"may transmit from now on", 6)
                                c.send("trx:0,false;")
                            finally:
                                c.close()
                            rows = [x.split("\t") for x in oa.ssh(r, f"cat {TCI_ALLOWED}").splitlines() if x]
                            mine = next((x for x in rows if x[0] == me), None)
                            out["always"] = {"answer": ans, "said": said[:60], "fields": len(mine or [])}
                            if not mine or len(mine) < 4 or TCI_UA not in mine[1] or not (mine[2].isdigit()
                                                                                         and mine[3].isdigit()):
                                raise Refused(f"{n}: Always kept {mine!r} (address, {TCI_UA}, two times wanted)")
                            if not ans or "false" not in ans.lower():
                                raise Refused(f"{n}: the start was answered {ans!r}, not trx:0,false;")
                            s.confirm(f"{said[:50]!r}; a line of {len(mine)} fields")
                        with o.step(f"{n}: through a restart (a test admin added): still allowed always") as s:
                            oa.gui_restart(o, n, "TCI's Always through a restart, a test admin added",
                                           _admin_line(admin, "Q9TST-admin", now))
                            listed = _tci_listed(r, admin)
                            out["after_restart"] = [x.get("name") for x in listed if x.get("ip") == me]
                            if not out["after_restart"]:
                                raise Refused(f"{n}: after the restart 'sessions' lists no TCI client from this computer "
                                              f"({len(listed)} TCI clients)")
                            s.confirm(f"listed as {out['after_restart']}")
                        with o.step(f"{n}: sixteen kept (a restart): Always is Allow once with its note, the file "
                                    f"unchanged") as s:
                            lines = "".join(f"192.0.2.{10 + k}\\tQ9TST-full-{k}\\t{now}\\t{now}\\n" for k in range(16))
                            oa.gui_restart(o, n, "sixteen TCI clients kept", f"printf '{lines}' > {TCI_ALLOWED}; sync")
                            md0 = _md5(r, TCI_ALLOWED)
                            listed = _tci_listed(r, admin)
                            c = _tci(r, port)
                            try:
                                ans, t0 = _ask_always(r, n, c)
                                said = oa.wait_msg(r, t0, r"no room to keep it", 6)
                                c.send("trx:0,false;")
                            finally:
                                c.close()
                            time.sleep(1.0)
                            out["full"] = {"kept_before": len(listed), "said": said[:80],
                                           "unchanged": _md5(r, TCI_ALLOWED) == md0}
                            if len(listed) != 16 or not out["full"]["unchanged"]:
                                raise Refused(f"{n}: with sixteen kept: {out['full']}")
                            s.confirm(f"{said[:70]!r}; the file unchanged")
                    finally:
                        pass
            finally:
                try:
                    # one command: stop, the files back (the GUI writes them as it ends, so not before), start
                    oa.gui_restart(o, n, "TCI's files and the paired browsers put back",
                                   "\n".join("set -- back\n" + KEEP_MNT.format(f=f) for f in TCI_FILES))
                finally:
                    o.changing -= 1
        return True, f"TCI's Always kept, through restarts, Allow once at sixteen, on both: {res}", res
    except CATCH as e:
        return False, str(e), res
    finally:
        oa.home_both(o)


# ==== The browser's key on TCI: no question (tci-browser-key-no-ask) ====

def t_tci_browser_key(o, s, l):
    """On S with TCI's Ask before TX on (tci.conf kept, put back): a TCI client from this computer that gives a
    no-TX browser session's key ('auth:TOKEN;', as the Panel and Screen pages do) and starts ('trx:0,true,tci;') is
    answered 'trx:0,false;' with no question on the screen (state ask 0) and nothing keyed; with the bench's TX
    session's key, at 0.1 W into the cable through the bench's gates (S armed, L listening), its start ('trx:0,true;')
    keys S at once without a question, and 'trx:0,false;' unkeys it"""
    S = o.r[s]
    toks = bench.load_json(os.path.join(bench.STATE, "tokens.json"), {}).get(s, {})
    res = {}
    try:
        if not toks.get("rx") or not toks.get("tx"):
            raise Refused(f"{s}: the bench's rx and tx sessions are both needed in tokens.json")
        conf = _get(S, "/api/tci")
        if not conf.get("enabled"):
            raise Refused(f"{s}: TCI is off ({conf})")
        port = int(conf.get("port", 50001))
        with oa.file_kept(S, "/mnt/tci.conf"):
            _call(S, "/api/tci", {"enabled": True, "port": port, "trust": conf.get("trust", "operate"),
                                  "tx_confirm": True})
            time.sleep(2.6)
            with o.step(f"{s}: a no-TX browser key's start: trx:0,false, no question, nothing keyed") as st_:
                t0 = time.time()
                c = _tci(S, port, "Q9TST-bench-browser")
                try:
                    c.send(f"auth:{toks['rx']};")
                    time.sleep(0.5)
                    c.send("trx:0,true,tci;")
                    ans = _trx(c)
                    asked = False
                    end = time.time() + 2.5
                    while time.time() < end:
                        asked = asked or S.state.get("ask") == 1
                        time.sleep(0.1)
                finally:
                    c.close()
                went = [t for t, on in list(S.tx_hist) if on and t >= t0]
                res["no_tx"] = {"answer": ans, "asked": asked, "keyed": bool(went)}
                if went:
                    S.stop()
                    raise Refused(f"{s} KEYED for a no-TX browser key")
                if not ans or "false" not in ans.lower() or asked:
                    raise Refused(f"{s}: the no-TX key's start: {res['no_tx']}")
                st_.confirm(f"{ans!r}, not asked")

            def body(watch):
                with o.step(f"{s}: the TX session's key: the start keys at once, no question; trx:0,false unkeys") \
                        as st2:
                    c = _tci(S, port, "Q9TST-bench-browser")
                    try:
                        c.send(f"auth:{toks['tx']};")
                        time.sleep(0.5)
                        t1 = time.time()
                        c.send("trx:0,true;")
                        S.wait("keyed by the TCI start", lambda: watch.why or S.tx or S.state.get("ask") == 1, 4)
                        keyed_s = round(time.time() - t1, 2)
                        asked = S.state.get("ask") == 1
                        hold_end = time.time() + 2.0
                        while time.time() < hold_end and not watch.why:
                            asked = asked or S.state.get("ask") == 1
                            time.sleep(0.1)
                        c.send("trx:0,false;")
                        S.wait("unkeyed", lambda: not S.tx, 4)
                    finally:
                        try:
                            c.send("trx:0,false;")
                        except OSError:
                            pass
                        c.close()
                    if watch.why:
                        raise Refused(watch.why)
                    res["tx"] = {"keyed_s": keyed_s, "asked": asked}
                    if asked or not [t for t, on in list(S.tx_hist) if on and t >= t1]:
                        raise Refused(f"{s}: the TX key's start: keyed {keyed_s} s, asked {asked}")
                    st2.confirm(f"keyed in {keyed_s} s, no question, unkeyed")
            H.over(o, s, l, F_HOME, 2, f"tci browser key {s}", body, w=H.W)
        return True, f"{s}: a browser's key on TCI is never asked: {res}", res
    except CATCH as e:
        return False, str(e), res
    finally:
        oa.home_both(o)


# ==== Wavelog's live link: the radio's address for Wavelog, the cadence (wavelog-address-for-wavelog,
#      wavelog-live-cadence) and the key's keeping (wavelog-key-storage-cli) ====

class _LiveWavelog:
    """Wavelog's api/radio as the live link posts to it, on this computer: each post kept (time, the radio's name,
    the body); mode 'ok' answers 200 success, '429' answers each radio's first post after it was set 429 with
    retry_after 60 (then success), '500' answers every post 500"""

    def __init__(self, r):
        self.key = "q9tstlive" + secrets.token_hex(8)
        self.mode, self.lock, self.posts, self.done429 = "ok", threading.Lock(), [], set()
        mock = self

        class Handler(BaseHTTPRequestHandler):
            protocol_version = "HTTP/1.0"

            def log_message(self, *a):
                pass

            def answer(self, code, obj):
                body = json.dumps(obj).encode()
                try:
                    self.send_response(code)
                    self.send_header("Content-Type", "application/json")
                    self.send_header("Content-Length", str(len(body)))
                    self.end_headers()
                    self.wfile.write(body)
                except OSError:
                    pass

            def do_GET(self):
                return self.answer(200 if self.path == "/ping" else 404, {"status": "ok"})

            def do_POST(self):
                n = int(self.headers.get("Content-Length") or 0)
                try:
                    body = json.loads(self.rfile.read(n) or b"{}")
                except ValueError:
                    body = {}
                if not self.path.endswith("/api/radio"):
                    return self.answer(404, {"status": "failed", "reason": "no such page"})
                radio = str(body.get("radio", ""))
                with mock.lock:
                    mock.posts.append((time.time(), radio, body))
                    mode = mock.mode
                    first = radio not in mock.done429
                    if mode == "429":
                        mock.done429.add(radio)
                if body.get("key") != mock.key:
                    return self.answer(401, {"status": "failed", "reason": "missing or invalid api key"})
                if mode == "429" and first:
                    return self.answer(429, {"status": "failed", "reason": "rate limit", "retry_after": 60})
                if mode == "500":
                    return self.answer(500, {"status": "error", "reason": "the bench's stand-in failing"})
                return self.answer(200, {"status": "success"})

        self.srv = ThreadingHTTPServer(("0.0.0.0", 0), Handler)
        self.srv.daemon_threads = True
        self.port = self.srv.server_address[1]
        self.url = f"http://{nw._mac_ip(r)}:{self.port}"
        threading.Thread(target=self.srv.serve_forever, daemon=True).start()

    def set(self, mode):
        with self.lock:
            self.mode = mode
            self.done429 = set()

    def of(self, radio, since=0.0):
        with self.lock:
            return [(t, b) for t, rn, b in self.posts if rn == radio and t >= since]

    def close(self):
        try:
            self.srv.shutdown()
            self.srv.server_close()
        except OSError:
            pass


def _reach(r, url):
    got = oa.ssh(r, "python3 -c \"import urllib.request as u;print(u.urlopen('%s/ping',timeout=6).status)\" 2>&1 | "
                    "tail -1; true" % url)
    if "200" not in got:
        raise Refused(f"{r.name} does not reach the stand-in on this computer ({url}): {got.strip()[-90:]!r} (this "
                      "computer's firewall?)")


def _live_setup(r, mock, cat=False, cat_url=""):
    """r's Wavelog URL and key the stand-in's (the upload off, Wavelog's own files kept by the caller), the live link
    on (cat: Tune from Wavelog too, so the posts carry cat_url)"""
    oa.ssh(r, "mkdir -p /mnt/field; rm -f /mnt/field/wavelog.queue /mnt/field/wavelog.state; printf 'enabled=0\\n' > "
              "/mnt/field/wavelog.conf")
    _call(r, "/api/wavelog", {"enabled": False, "url": mock.url, "key": mock.key, "station_id": "1",
                              "station_name": "BENCH", "verify_tls": True})
    return _call(r, "/api/wavelog/live", {"live": True, "cat": cat, "radio_name": "", "cat_url": cat_url,
                                          "cat_origin": ""})[1]


def _model(n):
    return n.upper()


def _expected_auto(r):
    """The radio's address for Wavelog by wavelog_live.auto_base's rule, from what the bench sees: https while port 443
    answers, the Tailscale name while Tailscale runs without Funnel, else its network address"""
    scheme = "https" if _listening(r, 443) else "http"
    ts = _get(r, "/api/tailscale")
    name = str(ts.get("name", "")).rstrip(".").lower()
    use_ts = ts.get("state") == "running" and ts.get("funnel") not in ("on", "starting") and name.endswith(".ts.net")
    return f"{scheme}://{name if use_ts else _ip(r)}", {"https": scheme == "https", "tailscale": ts.get("state"),
                                                         "funnel": ts.get("funnel")}


def _next_post(mock, radio, since, secs=15):
    end = time.time() + secs
    while time.time() < end:
        p = mock.of(radio, since)
        if p:
            return p[0]
        time.sleep(0.3)
    raise Refused(f"{radio}: no post to the stand-in within {secs} s")


def t_wl_address(o):
    """On each radio (its Wavelog files kept, put back byte for byte): the Wavelog URL and key a stand-in's on this
    computer, the live link and Tune from Wavelog on: GET /api/wavelog shows the radio's address for Wavelog in use
    (automatic: https while its HTTPS server answers, its Tailscale name while Tailscale runs without Funnel, else
    its network address), and the stand-in's posts carry cat_url = that address + /cat/TOKEN, the key and the radio's
    frequency; an address typed (http://q9tst-shack.example.org:8080): the next post carries it; a bad one (ftp://)
    refused 400; automatic again: the next post goes back to it; the link off: no more posts"""
    res = {}
    mock = None
    try:
        mock = _LiveWavelog(o.r[H.A])
        for n, r in _both(o):
            out = res[n] = {}
            _reach(r, mock.url)
            with oa.file_kept(r, *nw.WL_KEEP):
                with o.step(f"{n}: the live link on: the address in use is automatic's, the posts carry it") as s:
                    want, why = _expected_auto(r)
                    t0 = time.time()
                    st = _live_setup(r, mock, cat=True)
                    live = st.get("live") or {}
                    t, body = _next_post(mock, _model(n), t0)
                    out["auto"] = {"page": live.get("cat_url_auto"), "rule": want, "why": why,
                                   "posted": str(body.get("cat_url", ""))[:len(want) + 5]}
                    if live.get("cat_url_auto") != want:
                        raise Refused(f"{n}: the page's address in use {live.get('cat_url_auto')!r}, the rule gives "
                                      f"{want!r} ({why})")
                    if not str(body.get("cat_url", "")).startswith(want + "/cat/") or body.get("key") != mock.key:
                        raise Refused(f"{n}: the post's cat_url {str(body.get('cat_url'))[:60]!r} (from {want}/cat/), "
                                      f"key {'right' if body.get('key') == mock.key else 'WRONG'}")
                    if abs(int(body.get("frequency") or 0) - int(r.state.get("freq") or 0)) > 10:
                        raise Refused(f"{n}: the post's frequency {body.get('frequency')}, the radio {r.state.get('freq')}")
                    s.confirm(f"{want} ({why}); posted with it, {body.get('frequency')} Hz {body.get('mode')}")
                with o.step(f"{n}: an address typed: the next post carries it; ftp:// refused; automatic again") as s:
                    typed = "http://q9tst-shack.example.org:8080"
                    t0 = time.time()
                    _call(r, "/api/wavelog/live", {"live": True, "cat": True, "radio_name": "", "cat_url": typed,
                                                   "cat_origin": ""})
                    _, b1 = _next_post(mock, _model(n), t0)
                    bad, d = _call(r, "/api/wavelog/live", {"live": True, "cat": True, "cat_url": "ftp://x.example.org"},
                                   want=None)
                    t1 = time.time()
                    _call(r, "/api/wavelog/live", {"live": True, "cat": True, "radio_name": "", "cat_url": "",
                                                   "cat_origin": ""})
                    _, b2 = _next_post(mock, _model(n), t1)
                    out["typed"] = {"posted": str(b1.get("cat_url"))[:len(typed) + 5], "ftp": bad,
                                    "auto_again": str(b2.get("cat_url"))[:len(want) + 5]}
                    if not str(b1.get("cat_url", "")).startswith(typed + "/cat/"):
                        raise Refused(f"{n}: after typing {typed}: posted {str(b1.get('cat_url'))[:60]!r}")
                    if bad != 400 or not str(b2.get("cat_url", "")).startswith(want + "/cat/"):
                        raise Refused(f"{n}: ftp:// answered {bad}; automatic again posted {str(b2.get('cat_url'))[:60]!r}")
                    s.confirm(str(out["typed"]))
                with o.step(f"{n}: the live link off: no more posts") as s:
                    _call(r, "/api/wavelog/live", {"live": False, "cat": False})
                    time.sleep(2.0)
                    t2 = time.time()
                    time.sleep(8.0)
                    late = mock.of(_model(n), t2)
                    if late:
                        raise Refused(f"{n}: {len(late)} posts after the link went off")
                    s.confirm("none in 8 s")
        return True, f"the radio's address for Wavelog on both: {res}", res
    except CATCH as e:
        return False, str(e), res
    finally:
        if mock:
            mock.close()
        oa.home_both(o)


def _gaps(ts):
    return [round(b - a, 1) for a, b in zip(ts, ts[1:])]


def t_wl_cadence(o):
    """Both radios' live links posting to a stand-in Wavelog on this computer (their Wavelog files kept, put back
    byte for byte), both tuned alike: tuned every second for 12 s: nothing posted till the dial stands 1.5 s; every
    2.5 s for 30 s: posts at least 4 s apart, each of a frequency that stood 1.5 s; idle: the same again a minute after
    the last; the stand-in answers 429 retry_after 60 to a new frequency: the next post 60 s later, the page's line
    'Not sent since ...: Wavelog's rate limit' meanwhile, 'sent HH:MM:SS' after; it answers 500: tries 10, 20, 40,
    80 and 120 s apart, the line 'Not sent since ...: server HTTP 500'"""
    res = {n: {} for n in (H.A, H.B)}
    mock = None
    radios = _both(o)
    try:
        mock = _LiveWavelog(o.r[H.A])
        for _, r in radios:
            _reach(r, mock.url)
        with contextlib.ExitStack() as keep:
            for _, r in radios:
                keep.enter_context(oa.file_kept(r, *nw.WL_KEEP))
            with o.step("both on 14.200 USB; the live link on on both, posting") as s:
                o.both({"freq": F_HOME, "mode": 2})
                t0 = time.time()
                for n, r in radios:
                    _live_setup(r, mock)
                for n, _ in radios:
                    _next_post(mock, _model(n), t0, 15)
                s.confirm("first posts in")
            sched = []                      # (when set, frequency): the dial's every change

            def tune_both(f):
                for _, r in radios:
                    r.send(f"set freq {f}")
                sched.append((time.time(), f))
            with o.step("tuned every second for 12 s: nothing posted while the dial moves") as s:
                o.changing += 1
                try:
                    t1 = time.time()
                    for k in range(13):
                        tune_both(F_HOME + 1000 * (k + 1))
                        time.sleep(0.9)
                    t2 = time.time()
                finally:
                    o.changing -= 1
                o.both({"freq": sched[-1][1]})
                for n, _ in radios:
                    during = mock.of(_model(n), t1 + 2.0)
                    during = [p for p in during if p[0] < t2]
                    res[n]["moving"] = len(during)
                    if during:
                        raise Refused(f"{n}: {len(during)} posts while the dial moved every second")
                s.confirm("none")
            with o.step("every 2.5 s for 30 s: posts at least 4 s apart, each of a frequency that stood 1.5 s") as s:
                o.changing += 1
                try:
                    t3 = time.time()
                    for k in range(12):
                        tune_both(F_HOME + 20000 + 1000 * k)
                        time.sleep(2.5)
                    t4 = time.time()
                finally:
                    o.changing -= 1
                o.both({"freq": sched[-1][1]})
                time.sleep(3.0)
                for n, _ in radios:
                    ps = [p for p in mock.of(_model(n), t3) if p[0] <= t4 + 3.0]
                    g = _gaps([p[0] for p in ps])
                    unsettled = []
                    for t, b in ps:
                        f = int(b.get("frequency") or 0)
                        set_at = max((w for w, x in sched if x == f and w <= t), default=None)
                        if set_at is None or t - set_at < 1.4:
                            unsettled.append((f, None if set_at is None else round(t - set_at, 1)))
                    res[n]["steps"] = {"posts": len(ps), "gaps": g, "unsettled": unsettled}
                    if len(ps) < 3 or (g and min(g) < 3.9) or unsettled:
                        raise Refused(f"{n}: {res[n]['steps']}")
                s.confirm("; ".join(f"{n} {res[n]['steps']['posts']} posts, gaps {res[n]['steps']['gaps']}"
                                    for n, _ in radios))
            with o.step("idle: the same posted again a minute after the last") as s:
                last = {n: mock.of(_model(n))[-1][0] for n, _ in radios}
                time.sleep(max(0.0, max(last.values()) + 66 - time.time()))
                for n, _ in radios:
                    nxt = mock.of(_model(n), last[n] + 0.5)
                    res[n]["heartbeat_s"] = round(nxt[0][0] - last[n], 1) if nxt else None
                    if not nxt or not 59.0 <= nxt[0][0] - last[n] <= 63.0:
                        raise Refused(f"{n}: idle, the next post {res[n]['heartbeat_s']} s after the last (60 wanted)")
                s.confirm(str({n: res[n]["heartbeat_s"] for n, _ in radios}))
            with o.step("429 retry_after 60 to a new frequency: the next post 60 s later; the page's line says why") \
                    as s:
                mock.set("429")
                t5 = time.time()
                o.both({"freq": F_HOME + 40000})
                time.sleep(20)
                lines = {n: str((_get(r, "/api/wavelog").get("live") or {}).get("text", "")) for n, r in radios}
                time.sleep(max(0.0, t5 + 75 - time.time()))
                for n, r in radios:
                    ps = mock.of(_model(n), t5)
                    g = _gaps([p[0] for p in ps])
                    after = str((_get(r, "/api/wavelog").get("live") or {}).get("text", ""))
                    res[n]["429"] = {"gaps": g, "waiting": lines[n][:70], "after": after[:70]}
                    if len(ps) < 2 or not 59.5 <= g[0] <= 64.0:
                        raise Refused(f"{n}: after the 429: posts {g} s apart (60 wanted)")
                    if "Not sent since" not in lines[n] or "rate limit" not in lines[n] or "sent " not in after:
                        raise Refused(f"{n}: the page's line {lines[n]!r} while waiting, {after!r} after")
                s.confirm(str({n: res[n]["429"]["gaps"][:1] for n, _ in radios}))
            with o.step("500 to a new frequency: tries 10, 20, 40, 80, 120 s apart; the line says why") as s:
                mock.set("500")
                t6 = time.time()
                o.both({"freq": F_HOME + 50000})
                time.sleep(30)
                lines = {n: str((_get(r, "/api/wavelog").get("live") or {}).get("text", "")) for n, r in radios}
                end = t6 + 300
                while time.time() < end and any(len(mock.of(_model(n), t6)) < 6 for n, _ in radios):
                    time.sleep(2)
                mock.set("ok")
                want = [10, 20, 40, 80, 120]
                for n, _ in radios:
                    g = _gaps([p[0] for p in mock.of(_model(n), t6)])[:5]
                    res[n]["500"] = {"gaps": g, "line": lines[n][:70]}
                    if len(g) < 5 or any(not w - 0.6 <= x <= w + 3.0 for w, x in zip(want, g)):
                        raise Refused(f"{n}: tries after 500s {g} s apart ({want} wanted)")
                    if "Not sent since" not in lines[n] or "500" not in lines[n]:
                        raise Refused(f"{n}: the page's line {lines[n]!r} while failing")
                s.confirm(str({n: res[n]["500"]["gaps"] for n, _ in radios}))
            for n, r in radios:
                _call(r, "/api/wavelog/live", {"live": False, "cat": False}, want=None)
        return True, f"the live link's cadence on both: {res}", res
    except CATCH as e:
        return False, str(e), res
    finally:
        if mock:
            mock.close()
        oa.home_both(o)


def t_wl_key(o):
    """On each radio, Wavelog pointed at a stand-in on this computer (its files kept, put back byte for byte, the test
    QSOs taken out after): the key kept in /mnt/field/wavelog.conf, GET /api/wavelog and the Wavelog page saying only
    that one is set, never the key; the Files page lists wavelog.conf with no link and refuses it (403); no Backup
    member holds it; by hand over SSH 'x6100-wavelog test', 'stations' and 'sync' each print one line ('ok ...');
    with the upload on a test QSO goes to the stand-in; Clear: the key gone from the file and the page (Not set), the
    upload and the live link off, and the next test QSO goes nowhere"""
    res = {}
    try:
        for n, r in _both(o):
            out = res[n] = {}
            mock = nw._Wavelog(r, profiles=[(1, "Q9TST")])
            try:
                with nw._wl_bench(o, r, mock, "1"):
                    with o.step(f"{n}: the key in wavelog.conf, Set on the page, never shown; not on Files or in the "
                                f"Backup") as s:
                        st = _get(r, "/api/wavelog")
                        page_st, html = _web(r, "/wavelog")
                        conf = oa.ssh(r, "cat /mnt/field/wavelog.conf")
                        files_st, listing = _web(r, "/files/field/")
                        dl_st, _ = _web(r, "/files/field/wavelog.conf")
                        parts = _backup_parts(r)
                        members = _backup_members(r, parts) if parts else {}
                        in_backup = [k for k, v in members.items() if mock.key.encode() in v or "wavelog" in k]
                        linked = re.search(r'href="[^"]*wavelog\.conf"', str(listing))
                        out.update(set=st.get("key"), shown=mock.key in json.dumps(st) or mock.key in str(html),
                                   in_file=f"key={mock.key}" in conf, files=(files_st, "wavelog.conf" in str(listing),
                                                                             bool(linked), dl_st),
                                   backup_parts=parts, in_backup=in_backup)
                        if st.get("key") is not True or out["shown"] or not out["in_file"]:
                            raise Refused(f"{n}: key set {st.get('key')}, shown {out['shown']}, in the file "
                                          f"{out['in_file']}")
                        if files_st != 200 or "wavelog.conf" not in str(listing) or linked or dl_st != 403:
                            raise Refused(f"{n}: the Files page: {out['files']} (listed, no link, 403 wanted)")
                        if in_backup or page_st != 200:
                            raise Refused(f"{n}: in the Backup {in_backup}; the page {page_st}")
                        s.confirm(f"Set; in the file; Files lists it unlinked, 403; Backup parts {parts} without it")
                    with o.step(f"{n}: by hand: x6100-wavelog test, stations, sync: one line each") as s:
                        got = {}
                        for cmd in ("test", "stations", "sync"):
                            lines = [x for x in oa.ssh(r, f"x6100-wavelog {cmd} 2>/dev/null; true", 120).splitlines()
                                     if x.strip()]
                            got[cmd] = lines
                        out["cli"] = {k: (len(v), v[0][:60] if v else "") for k, v in got.items()}
                        bad = [k for k, v in got.items() if len(v) != 1 or mock.key in v[0]]
                        if bad or not got["test"][0].startswith("ok ") or "Q9TST" not in got["stations"][0]:
                            raise Refused(f"{n}: by hand: {out['cli']}")
                        s.confirm(str(out["cli"]))
                    with o.step(f"{n}: the upload on: a test QSO goes; Clear: the key gone, the next goes nowhere") as s:
                        nw._log_qso(r, "Q7TST|59|59|BENCH")
                        _until(f"{n}: Q7TST at the stand-in", lambda: "Q7TST" in mock.calls(posts=True), 40, 1.0)
                        st = _call(r, "/api/wavelog", {"remove": True})[1]
                        conf = oa.ssh(r, "cat /mnt/field/wavelog.conf 2>/dev/null; true")
                        nw._log_qso(r, "Q8TST|59|59|BENCH")
                        time.sleep(25)
                        out["clear"] = {"key": st.get("key"), "enabled": st.get("enabled"),
                                        "live": (st.get("live") or {}).get("on"), "key_line": "key=" in conf,
                                        "posted_after": "Q8TST" in mock.calls(posts=True)}
                        c = out["clear"]
                        if c["key"] or c["enabled"] or c["live"] or c["key_line"] or c["posted_after"]:
                            raise Refused(f"{n}: after Clear: {c}")
                        s.confirm(str(c))
            finally:
                mock.close()
        return True, f"the Wavelog key kept, never shown, cleared on both; the helper by hand: {res}", res
    except CATCH as e:
        return False, str(e), res
    finally:
        oa.home_both(o)


# ==== Frequencies > Bands (web-bands-page) ====

# src/cfg/db.cpp region_bands: the rows whose edges follow the IARU region, (id, name, [Region 1, 2, 3 edges])
REGION_BANDS = [(1, "160m", [(1810000, 2000000), (1800000, 2000000), (1800000, 2000000)]),
                (2, "80m", [(3500000, 3800000), (3500000, 4000000), (3500000, 3900000)]),
                (4, "40m SSB", [(7040000, 7200000), (7040000, 7300000), (7040000, 7200000)]),
                (12, "6m", [(50000000, 53900000), (50000000, 54000000), (50000000, 54000000)])]


def _iaru(plan):
    """The Bands page's plans (Auto, IARU 1, 2, 3, US Extra ... Technician) as an IARU region: the US's is 2"""
    return {1: 1, 2: 2, 3: 3}.get(int(plan), 2)


def t_bands_page(o):
    """On each radio: Frequencies > Bands served with its band-plan line; GET /api/bands lists the bands by start with
    their parameters; the rows that follow the band plan (160m, 80m, 40m SSB, 6m) have the edges of the region the
    radio uses (GET /api/display band_region_now), or they were edited and say so; an active band overlapping an
    inactive broadcast band (80m over Broadcast 75m in Region 2) is in the list, and saving 80m as it is is taken;
    17m's default mode changed on the page (POST /api/bands/<id>) reads back changed, then the original back; 17m
    moved over 15m refused (overlap) and nothing changed"""
    res = {}
    try:
        for n, r in _both(o):
            out = res[n] = {}
            with o.step(f"{n}: the Bands page, its list, the region's edges, an overlap with an inactive broadcast band") \
                    as s:
                st, html = _web(r, "/bands")
                bands = _get(r, "/api/bands")
                disp = _get(r, "/api/display")
                region = _iaru(disp.get("band_region_now") or 0)
                by_id = {b["id"]: b for b in bands}
                follow = {}
                for bid, name, edges in REGION_BANDS:
                    b = by_id.get(bid)
                    if not b:
                        follow[name] = "missing"
                        continue
                    have = (b["start_freq"], b["stop_freq"])
                    follow[name] = "region" if have == edges[region - 1] else \
                        ("ANOTHER REGION" if have in edges else "edited")
                inactive_bc = [b for b in bands if 100 <= b["id"] <= 199 and not b["type"]]
                overlaps = [(a["name"], c["name"]) for a in bands if a["type"] for c in inactive_bc
                            if a["start_freq"] < c["stop_freq"] and c["start_freq"] < a["stop_freq"]]
                out.update(page=st, bands=len(bands), region=region, how=disp.get("band_region_how"), follow=follow,
                           overlaps=overlaps[:4])
                if st != 200 or "band_plan_line" not in str(html) or len(bands) < 10:
                    raise Refused(f"{n}: the page {st}, {len(bands)} bands")
                if any(v in ("missing", "ANOTHER REGION") for v in follow.values()):
                    raise Refused(f"{n}: the band plan's rows for Region {region}: {follow}")
                b80 = by_id.get(2)
                if region == 2 and follow.get("80m") == "region" and not overlaps:
                    raise Refused(f"{n}: 80m to 4 MHz overlaps no inactive broadcast band in the list")
                st80, d80 = _call(r, "/api/bands/2", {k: b80[k] for k in ("name", "start_freq", "stop_freq", "type")},
                                  want=None)
                out["save_80m"] = st80
                if st80 != 200:
                    raise Refused(f"{n}: saving 80m as it is: {st80} {_msg(d80)[:100]}")
                s.confirm(f"{len(bands)} bands; Region {region} ({disp.get('band_region_how')}): {follow}; overlaps "
                          f"{overlaps[:2]}")
            with o.step(f"{n}: 17m's default mode changed and back; 17m over 15m refused") as s:
                b17 = next((b for b in bands if b["name"].lower() == "17m"), None)
                b15 = next((b for b in bands if b["name"].lower() == "15m"), None)
                if not b17 or not b15:
                    raise Refused(f"{n}: no 17m or 15m in the list")
                m0 = int(b17["params"].get("vfoa_mode", 2))
                m1 = 0 if m0 != 0 else 2
                base = {k: b17[k] for k in ("name", "start_freq", "stop_freq", "type")}
                try:
                    _call(r, f"/api/bands/{b17['id']}", dict(base, params={"vfoa_mode": m1}))
                    got1 = next(b for b in _get(r, "/api/bands") if b["id"] == b17["id"])["params"].get("vfoa_mode")
                finally:
                    _call(r, f"/api/bands/{b17['id']}", dict(base, params={"vfoa_mode": m0}), want=None)
                got0 = next(b for b in _get(r, "/api/bands") if b["id"] == b17["id"])["params"].get("vfoa_mode")
                st_o, d_o = _call(r, f"/api/bands/{b17['id']}", dict(base, stop_freq=b15["start_freq"] + 10000),
                                  want=None)
                after = next(b for b in _get(r, "/api/bands") if b["id"] == b17["id"])
                out["mode"] = {"was": m0, "set": got1, "back": got0, "overlap": (st_o, _msg(d_o)[:60])}
                if got1 != m1 or got0 != m0:
                    raise Refused(f"{n}: 17m's mode {m0} -> {got1} (asked {m1}) -> {got0}")
                if st_o != 400 or "overlap" not in _msg(d_o).lower() or after["stop_freq"] != b17["stop_freq"]:
                    raise Refused(f"{n}: 17m over 15m: {st_o} {_msg(d_o)[:80]!r}, its stop now {after['stop_freq']}")
                s.confirm(str(out["mode"]))
        return True, f"the Bands page's list, region edges, overlaps and a mode change on both: {res}", res
    except CATCH as e:
        return False, str(e), res
    finally:
        oa.home_both(o)


# ==== Frequencies > Digital modes (web-digital-modes-page) ====

PSK = 6                         # src/cfg/digital_modes.h: FT8 0, FT4 1, JS8 2, JS8 GhostNet 3, WSPR 4, FT2 5, PSK 6...


def t_digital_modes_page(o):
    """On each radio: Frequencies > Digital modes served (the apps' frequencies, the PSK/Olivia/JTTY card, WSPR's
    hopping); GET /api/digital_modes lists FT8, FT4, JS8, WSPR and FT2 frequencies; /api/digital_modes/lists the
    band plan and the band keys' lists; a PSK frequency of the test's added (PUT): in the list and in PSK's band-key
    list as the user's own; the same again refused (already there); deleted: gone from both; WSPR's Hop switched on
    the page (POST /api/display) and read back through the remote's cfg?, then put back"""
    res = {}
    try:
        for n, r in _both(o):
            out = res[n] = {}
            with o.step(f"{n}: the page, the apps' lists, the band keys' lists") as s:
                st, html = _web(r, "/digital_modes")
                lst = _get(r, "/api/digital_modes")
                keys = _get(r, "/api/digital_modes/lists")
                types = sorted({x["type"] for x in lst})
                out.update(page=st, entries=len(lst), types=types, plan=keys.get("plan"), region=keys.get("region"),
                           key_lists=sorted((keys.get("lists") or {}).keys()))
                if st != 200 or not {0, 1, 2, 4}.issubset(types) or "lists" not in keys:
                    raise Refused(f"{n}: page {st}, types {types}, lists {sorted(keys)}")
                s.confirm(f"{len(lst)} frequencies of types {types}; band keys {out['key_lists']}")
            f = 14077700 + (7 if n == H.B else 0) * 100
            with o.step(f"{n}: a PSK frequency added: listed, in the band keys' list; again refused; deleted") as s:
                body = {"label": "Q9TST", "freq": f, "mode": 3, "type": PSK}
                try:
                    _call(r, "/api/digital_modes", body, method="PUT", want=201)
                    mine = [x for x in _get(r, "/api/digital_modes") if x["freq"] == f and x["type"] == PSK]
                    psk = (_get(r, "/api/digital_modes/lists").get("lists") or {}).get(str(PSK)) or []
                    dup, d = _call(r, "/api/digital_modes", body, method="PUT", want=None)
                finally:
                    for x in [x for x in _get(r, "/api/digital_modes") if x["freq"] == f and x["type"] == PSK]:
                        _call(r, f"/api/digital_modes/{x['id']}", method="DELETE", want=None)
                gone = not [x for x in _get(r, "/api/digital_modes") if x["freq"] == f and x["type"] == PSK]
                psk2 = (_get(r, "/api/digital_modes/lists").get("lists") or {}).get(str(PSK)) or []
                out["psk"] = {"listed": len(mine), "key_list_own": [f, 1] in psk, "dup": (dup, _msg(d)[:50]),
                              "gone": gone, "key_list_after": [f, 1] in psk2}
                p = out["psk"]
                if p["listed"] != 1 or not p["key_list_own"] or dup != 400 or not gone or p["key_list_after"]:
                    raise Refused(f"{n}: {p}")
                s.confirm(str(p))
            with o.step(f"{n}: WSPR's Hop on the page, read back on the radio, put back") as s:
                h0 = int(_get(r, "/api/display").get("wspr_hop") or 0)
                try:
                    _call(r, "/api/display", {"name": "wspr_hop", "val": 1 - h0})
                    got = oa.wait_cfg(r, "WSPR Hop", lambda v: str(v) == str(1 - h0), "wspr_hop", 6)
                finally:
                    _call(r, "/api/display", {"name": "wspr_hop", "val": h0}, want=None)
                out["hop"] = (h0, got)
                s.confirm(f"{h0} -> {got} -> {h0}")
        return True, f"the Digital modes page's lists, a PSK frequency and WSPR's Hop on both: {res}", res
    except CATCH as e:
        return False, str(e), res
    finally:
        oa.home_both(o)


# ==== Operating > Cluster (web-cluster-page) ====

class _Cluster:
    """A DX cluster node on this computer: 'login: ', the call taken, a prompt, then nothing (no spots). Keeps whether
    a radio logged in (never what call)"""

    def __init__(self, r):
        self.logins, self.lock = 0, threading.Lock()
        self.sock = socket.socket()
        self.sock.setsockopt(socket.SOL_SOCKET, socket.SO_REUSEADDR, 1)
        self.sock.bind(("0.0.0.0", 0))
        self.sock.listen(4)
        self.port = self.sock.getsockname()[1]
        self.ip = nw._mac_ip(r)
        self.on = True
        threading.Thread(target=self._accept, daemon=True).start()

    def _accept(self):
        while self.on:
            try:
                c, _ = self.sock.accept()
            except OSError:
                return
            threading.Thread(target=self._one, args=(c,), daemon=True).start()

    def _one(self, c):
        try:
            c.settimeout(60)
            c.sendall(b"Welcome to the bench's node\r\nlogin: ")
            got = c.recv(200)
            if got.strip():
                with self.lock:
                    self.logins += 1
                c.sendall(b"Hello, this is BENCH-1\r\nBENCH-1 >\r\n")
            while self.on and c.recv(200):
                pass
        except OSError:
            pass
        finally:
            c.close()

    def close(self):
        self.on = False
        try:
            self.sock.close()
        except OSError:
            pass


def _cluster_link(r, pred, secs, what):
    return _until(f"{r.name}: the cluster link {what}", lambda: (lambda d: d if pred(d) else None)(
        _get(r, "/api/cluster/link")), secs, 1.0)


def t_cluster_page(o):
    """On each radio (/mnt/cluster.conf kept, put back by the page's own calls and then byte for byte): Operating >
    Cluster served; a test server on this computer added (POST /api/cluster/servers): cluster.conf has it; a test
    alert added and deleted; Use on it: the radio's link (GET /api/cluster/link) goes there and logs in (the Link
    card's status line), the stand-in node sees the login; the Link card's switch off (POST /api/cluster/link): the
    link off, on again: back; on the radio APP > Cluster's Link key (page 2) switches the link off: GET /api/cluster
    says so, and on again; the server in use back, the test server deleted (DELETE): gone from the file"""
    res = {}
    node = None
    try:
        node = _Cluster(o.r[H.A])
        for n, r in _both(o):
            out = res[n] = {}
            with oa.file_kept(r, "/mnt/cluster.conf"):
                c0 = _get(r, "/api/cluster")
                h0, p0, en0, login0 = c0["host"], int(c0["port"]), c0.get("enabled", True), c0.get("login", "")
                try:
                    with o.step(f"{n}: the page; a test server added (in cluster.conf); a test alert added, deleted") \
                            as s:
                        st, html = _web(r, "/cluster")
                        _call(r, "/api/cluster/servers", {"name": "Q9TST bench node", "host": node.ip,
                                                          "port": node.port})
                        conf = oa.ssh(r, "cat /mnt/cluster.conf")
                        line = f"server=Q9TST bench node|{node.ip}|{node.port}"
                        _call(r, "/api/cluster/alerts", {"pattern": "Q9TST", "bands": [20], "mode": "CW"})
                        al = _get(r, "/api/cluster").get("alerts") or []
                        i = next((k for k, a in enumerate(al) if a.get("pattern") == "Q9TST"), None)
                        if i is not None:
                            _call(r, f"/api/cluster/alerts/{i}", method="DELETE")
                        al2 = [a.get("pattern") for a in (_get(r, "/api/cluster").get("alerts") or [])]
                        out.update(page=st, server_in_file=line in conf, alert_added=i is not None,
                                   alert_gone="Q9TST" not in al2)
                        if st != 200 or not out["server_in_file"] or i is None or not out["alert_gone"]:
                            raise Refused(f"{n}: {out}")
                        s.confirm("served; the server in the file; the alert added and deleted")
                    with o.step(f"{n}: Use the test server: the radio's link goes there and logs in") as s:
                        if not en0:                 # the link off as found: on for the test, off again after
                            _call(r, "/api/cluster/link", {"enabled": True, "login": login0})
                        servers = _get(r, "/api/cluster")["servers"]
                        k = next(i for i, x in enumerate(servers) if x["host"] == node.ip and x["port"] == node.port)
                        n0 = node.logins
                        _call(r, f"/api/cluster/use/{k}")
                        lk = _cluster_link(r, lambda d: d.get("server") == f"{node.ip}:{node.port}" and
                                           d.get("state") == "connected" and str(d.get("text", "")).startswith(
                                               "Logged in as"), 90, "logged in at the test node")
                        _until(f"{n}: the test node's login", lambda: node.logins > n0, 20)
                        out["use"] = {"state": lk.get("state"), "logged_in": True, "stale": lk.get("stale")}
                        s.confirm(f"{lk.get('state')}, logged in at the test node")
                    with o.step(f"{n}: the Link card's switch off and on") as s:
                        _call(r, "/api/cluster/link", {"enabled": False, "login": login0})
                        off = _cluster_link(r, lambda d: d.get("state") == "off", 30, "off")
                        _call(r, "/api/cluster/link", {"enabled": True, "login": login0})
                        on = _cluster_link(r, lambda d: d.get("state") == "connected", 90, "back")
                        out["link"] = (off.get("text"), on.get("state"))
                        s.confirm(f"{off.get('text')!r}, then {on.get('state')}")
                    with o.step(f"{n}: APP > Cluster's Link key on the radio: off in GET /api/cluster, on again") as s:
                        oa.open_both(o, 113, "Cluster", same=True)
                        try:
                            oa.press_label(r, r"^Link\b", ("Cluster",))
                            off = _until(f"{n}: enabled false on the page", lambda: _get(r, "/api/cluster")
                                         .get("enabled") is False, 10)
                            oa.press_label(r, r"^Link\b", ("Cluster",))
                            on = _until(f"{n}: enabled true on the page", lambda: _get(r, "/api/cluster")
                                        .get("enabled") is True, 10)
                        finally:
                            oa.close_both(o)
                        out["radio_side"] = (bool(off), bool(on))
                        s.confirm("off, then on, both seen on the page")
                finally:
                    with o.step(f"{n}: the server in use back, the test server deleted, the link as found") as s:
                        servers = _get(r, "/api/cluster")["servers"]
                        k0 = next((i for i, x in enumerate(servers) if x["host"] == h0 and x["port"] == p0), None)
                        if k0 is not None:
                            _call(r, f"/api/cluster/use/{k0}", want=None)
                        servers = _get(r, "/api/cluster")["servers"]
                        kt = next((i for i, x in enumerate(servers) if x["host"] == node.ip and x["port"] == node.port),
                                  None)
                        if kt is not None:
                            _call(r, f"/api/cluster/servers/{kt}", method="DELETE", want=None)
                        _call(r, "/api/cluster/link", {"enabled": en0, "login": login0}, want=None)
                        c1 = _get(r, "/api/cluster")
                        conf = oa.ssh(r, "cat /mnt/cluster.conf")
                        out["back"] = {"host": c1["host"] == h0 and int(c1["port"]) == p0,
                                       "test_server_gone": str(node.port) not in conf}
                        if not all(out["back"].values()):
                            raise Refused(f"{n}: not as found: {out['back']}")
                        s.confirm(str(out["back"]))
        return True, f"the Cluster page's servers, Use, alerts and Link card on both, the radio's Link key seen: {res}", res
    except CATCH as e:
        return False, str(e), res
    finally:
        if node:
            node.close()
        oa.home_both(o)


# ==== Operating > CW messages (web-cw-messages-page) and Delete's Undo (web-delete-undo) ====

def _cw_list(r):
    d = _get(r, "/api/cw_messages")
    return d.get("messages") or [], d.get("max")


def _msg_cw_row(o, r, index):
    """MSG > CW on r's classic screen in CW, its row index focused: its list's chosen row (the remote's focus? 'cell':
    the window keeps the focus itself, and its whole text, every label of it, was taken for the row until
    2026-11-29). Closed again"""
    import orch_cable as oc
    m = oc.MsgCw(r, index)
    try:
        time.sleep(0.5)
        f = oa.focus(r)
        return str(f.get("cell") if "cell" in f else f.get("text") or "")
    finally:
        m.close()


def t_cw_messages_page(o):
    """On each radio, both on 14.040 CW: Operating > CW messages served; a test message added (POST): the list has it
    (64 at most a message) and the radio's MSG > CW shows it at its place (the MFK's focus on that row); edited (PUT):
    MSG > CW shows the new text; 64 characters taken, 65 refused 400 and a character outside ASCII refused; deleted:
    gone from the list and from MSG > CW's row"""
    res = {}
    texts = ("Q9TST BENCH CW", "Q9TST BENCH EDIT")
    try:
        with o.step("both on 14.040 CW"):
            o.both({"freq": 14040000, "mode": 4})
        for n, r in _both(o):
            out = res[n] = {}
            st, html = _web(r, "/cw_messages")
            lst0, mx = _cw_list(r)
            mid = None
            try:
                with o.step(f"{n}: a test message added: listed, and in MSG > CW at its place") as s:
                    _call(r, "/api/cw_messages", {"text": texts[0]})
                    lst, _ = _cw_list(r)
                    mid = max(x["id"] for x in lst if x["text"] == texts[0])
                    idx = [x["id"] for x in lst].index(mid)
                    shown = _msg_cw_row(o, r, idx)
                    out.update(page=st, max=mx, index=idx, shown=shown)
                    if st != 200 or mx != 64 or shown.strip() != texts[0]:
                        raise Refused(f"{n}: page {st}, max {mx}; MSG > CW row {idx} shows {shown!r}")
                    s.confirm(f"row {idx} shows {shown!r}")
                with o.step(f"{n}: edited: MSG > CW shows the new text; 64 taken, 65 and non-ASCII refused") as s:
                    _call(r, f"/api/cw_messages/{mid}", {"text": texts[1]}, method="PUT")
                    shown = _msg_cw_row(o, r, idx)
                    a, _ = _call(r, f"/api/cw_messages/{mid}", {"text": "Q" * 64}, method="PUT", want=None)
                    b, db = _call(r, f"/api/cw_messages/{mid}", {"text": "Q" * 65}, method="PUT", want=None)
                    c, dc = _call(r, "/api/cw_messages", {"text": "Q9TST é"}, want=None)
                    now = {x["id"]: x["text"] for x in _cw_list(r)[0]}
                    out.update(edited=shown, len64=a, len65=(b, _msg(db)[:40]), non_ascii=c)
                    if shown.strip() != texts[1] or a != 200 or b != 400 or c != 400 or now.get(mid) != "Q" * 64:
                        raise Refused(f"{n}: {out}")
                    s.confirm(f"{shown!r}; 64 {a}, 65 {b}, non-ASCII {c}")
                with o.step(f"{n}: deleted: gone from the list and from MSG > CW") as s:
                    _call(r, f"/api/cw_messages/{mid}", method="DELETE")
                    lst, _ = _cw_list(r)
                    gone = mid not in [x["id"] for x in lst]
                    shown = _msg_cw_row(o, r, idx) if idx < len(lst) else ""
                    out["deleted"] = {"gone": gone, "row_now": shown}
                    if not gone or shown.strip() in texts or shown.strip() == "Q" * 64:
                        raise Refused(f"{n}: after the delete: {out['deleted']}")
                    mid = None
                    s.confirm(f"gone; row {idx} now {shown!r}")
            finally:
                if mid is not None:
                    _call(r, f"/api/cw_messages/{mid}", method="DELETE", want=None)
            if [x["text"] for x in _cw_list(r)[0]] != [x["text"] for x in lst0]:
                raise Refused(f"{n}: the CW messages not as found after the test")
        return True, f"CW messages added, edited, refused and deleted on the page and seen in MSG > CW on both: {res}", res
    except CATCH as e:
        return False, str(e), res
    finally:
        try:
            o.both({"freq": F_HOME, "mode": 2})
        except CATCH:
            pass
        oa.home_both(o)


def _row_of(page, text):
    """The CW messages page's row whose field holds text: its data-key, or None"""
    return page.evaluate("(t) => { for (const tr of document.querySelectorAll('#messages tbody tr')) { const i = "
                         "tr.querySelector('input'); if (i && i.value === t) return tr.getAttribute('data-key'); } "
                         "return null; }", text)


def _plant_log(r, name, call):
    hdr = "Bench activation log (orch web-delete-undo)\n<ADIF_VER:5>3.1.8 <PROGRAMID:5>BENCH <eoh>\n"
    rec = (f"<CALL:{len(call)}>{call} <QSO_DATE:8>20000101 <TIME_ON:4>1200 <BAND:3>20m <MODE:2>CW "
           "<RST_SENT:3>599 <RST_RCVD:3>599 <eor>\n")
    _put_bytes(r, f"/mnt/field/logs/{name}", (hdr + rec).encode())


def t_delete_undo(o):
    """On each radio's pages in Chromium: CW messages: of two test messages the first deleted (its question names it),
    the status line offers Undo, pressed within 20 s: the message is back where it was (before the second, as the
    manual says); the second deleted and Undo left alone: gone after 20 s; Logs: a test QSO's Delete asks a question
    that says it cannot be undone (answered no: the QSO stays); Field Ops: a test activation log's Delete the same
    (answered no: the file stays). Every test entry taken out after"""
    res = {}
    a_txt, b_txt = "Q9TST UNDO A", "Q9TST UNDO B"
    log_name = "Q9TST-BENCH-UNDO.adi"
    try:
        for n, r in _both(o):
            out = res[n] = {}
            try:
                with o.step(f"{n}: CW messages: delete the first of two, Undo: back where it was") as s:
                    for t in (a_txt, b_txt):
                        _call(r, "/api/cw_messages", {"text": t})
                    order0 = [x["text"] for x in _cw_list(r)[0]]
                    with _page(r, "/cw_messages") as (page, _):
                        asked = _dialogs(page)
                        _wait_page(page, "the test messages' rows", f"(() => {{ for (const i of document."
                                   f"querySelectorAll('#messages tbody input')) if (i.value === {json.dumps(b_txt)}) "
                                   f"return true; return false; }})()", 15)
                        key = _row_of(page, a_txt)
                        page.click(f"#messages tbody tr[data-key='{key}'] button.remove")
                        said = _status_text(page, "#status", 10, r"Deleted")
                        page.click("#status button")
                        back = _status_text(page, "#status", 10, r"Brought back|Not brought")
                        order1 = [x["text"] for x in _cw_list(r)[0]]
                        out["undo"] = {"asked": (asked[-1] if asked else "")[:60], "said": said.strip()[:60],
                                       "back": back.strip()[:60], "before": order0.index(a_txt) < order0.index(b_txt),
                                       "after_place": (order1.index(a_txt) < order1.index(b_txt)) if a_txt in order1
                                       else None}
                        u = out["undo"]
                        if not asked or a_txt not in asked[-1] or a_txt not in order1:
                            raise Refused(f"{n}: delete and Undo: {u}")
                        if not u["after_place"]:
                            raise Refused(f"{n}: Undo brought {a_txt!r} back at the end of the list, not where it was "
                                          f"(before {b_txt!r}): the page says {back.strip()!r}")
                        s.confirm(str(u))
                        with o.step(f"{n}: the second deleted, Undo left: gone after 20 s") as s2:
                            key = _row_of(page, b_txt)
                            page.click(f"#messages tbody tr[data-key='{key}'] button.remove")
                            _status_text(page, "#status", 10, r"Deleted")
                            had = page.evaluate("!!document.querySelector('#status button')")
                            time.sleep(21)
                            left = page.evaluate("!!document.querySelector('#status button')")
                            out["expiry"] = {"undo_offered": had, "after_20s": left}
                            if not had or left:
                                raise Refused(f"{n}: Undo offered {had}, still there after 20 s {left}")
                            s2.confirm("offered, gone after 20 s")
                with o.step(f"{n}: Logs and Field Ops: a QSO's and an activation log's Delete say they cannot be "
                            f"undone (answered no)") as s:
                    with nw._qso_quiet(r):
                        nw._log_qso(r, "Q9TST|59|59|BENCH")
                        _plant_log(r, log_name, "Q8TST")
                        with _page(r, "/logs") as (page, _):
                            asked = _dialogs(page, accept=False)
                            _wait_page(page, "the test QSO's row", "(() => { for (const tr of document.querySelectorAll"
                                       "('table.log tbody tr')) if (tr.innerText.indexOf('Q9TST') >= 0) return true; "
                                       "return false; })()", 20)
                            page.locator("table.log tbody tr", has_text="Q9TST").first.locator("button.remove").click()
                            page.wait_for_timeout(1000)     # the confirm answered meanwhile
                            q_left = bool(nw._logs_item(r, "Q9TST"))
                        with _page(r, "/field") as (page2, _):
                            asked2 = _dialogs(page2, accept=False)
                            _wait_page(page2, "the test log", f"document.body.innerText.indexOf({json.dumps(log_name)}) "
                                       ">= 0", 20)
                            page2.locator("#logs tbody tr", has_text=log_name).first.locator(
                                "button", has_text="Delete").click()
                            page2.wait_for_timeout(1000)     # the confirm answered meanwhile
                        f_left = bool(oa.ssh(r, f"ls /mnt/field/logs/{log_name} 2>/dev/null; true").strip())
                        out["no_undo"] = {"qso_q": (asked[-1] if asked else "")[:90], "qso_kept": q_left,
                                          "log_q": (asked2[-1] if asked2 else "")[:90], "log_kept": f_left}
                        x = out["no_undo"]
                        # the whole questions: "cannot be undone" comes after the first 90 characters kept to show
                        # (11-29: both said it, the test looked in the cut text)
                        q1, q2 = (asked[-1] if asked else ""), (asked2[-1] if asked2 else "")
                        if "cannot be undone" not in q1.lower() or "cannot be undone" not in q2.lower() or \
                                not x["qso_kept"] or not x["log_kept"]:
                            raise Refused(f"{n}: {x}")
                    s.confirm(str(out["no_undo"]))
            finally:
                for x in _cw_list(r)[0]:
                    if x["text"] in (a_txt, b_txt):
                        _call(r, f"/api/cw_messages/{x['id']}", method="DELETE", want=None)
                oa.ssh(r, f"rm -f /mnt/field/logs/{log_name}")
        return True, f"Delete's question and Undo on both: {res}", res
    except CATCH as e:
        return False, str(e), res
    finally:
        oa.home_both(o)


# ==== Remote > Direction finder: the page, its Tune and targets, its GPS card, the KrakenSDR (web-df-page,
#      web-df-tune-targets, web-df-btgps-card, web-direction-finder-page) ====

DF_METHODS = ("MUSIC", "BARTLETT", "CAPON", "MEM", "TNA", "ROOT-MUSIC")     # app_df.c methods[]


def _f3_method(r):
    """Page I's F3 as the remote's fkeys? gives it ('METHOD MUSIC' on one line, 'METHOD\\nMUSIC' before 12-04): the
    method's name"""
    t = " ".join(oa.fkeys(r)[0][2].split()).upper()
    return t[len("METHOD "):] if t.startswith("METHOD ") else t


def t_df_page(o):
    """On each radio with page I on the test source (x6x00-df's five synthetic channels): Remote > Direction finder
    in Chromium at a browser's size: running, the compass drawn, the bearing line, the band and the channels' table;
    METHOD changed on the web page: page I's F3 shows it; F3 pressed on page I: the web page's METHOD follows; every
    DF setting put back as found"""
    res = {}
    try:
        for n, r in _both(o):
            out = res[n] = {}
            with nw._df_on(o, n):
                with _page(r, "/df", viewport={"width": 1280, "height": 900}) as (page, _):
                    with o.step(f"{n}: the page running on the test source: compass, bearing, band, channels") as s:
                        state = _wait_page(page, "running", "(() => { const t = document.getElementById('state')"
                                           ".innerText; return t && !/NO KRAKEN|NOT RUNNING|READING|DID NOT|STARTING/"
                                           ".test(t) ? t : ''; })()", 25)
                        # the bearing is drawn in #brg ('123.4°'); #brgkv has a degree only for other peaks or a
                        # heading, so one source with no heading showed none there (12-04)
                        _wait_page(page, "a bearing", "/\\d+(\\.\\d)?\\s*\\u00b0/.test(document.getElementById('brg')"
                                   ".innerText)", 20)
                        look = page.evaluate("(() => ({compass: !!document.getElementById('compass'), "
                                             "band: document.getElementById('band').options.length, "
                                             "chs: document.querySelectorAll('#chs tr, #chs li, #chs label').length, "
                                             "brg: document.getElementById('brg').innerText.slice(0, 80), "
                                             "width: document.documentElement.scrollWidth}))()")
                        out["look"] = dict(look, state=state[:30])
                        if not look["compass"] or look["band"] < 2 or look["chs"] < 4 or look["width"] > 1300:
                            raise Refused(f"{n}: the page shows {look}")
                        s.confirm(str(look))
                    with o.step(f"{n}: METHOD on the web page shown on page I's F3; F3 on page I shown on the page") \
                            as s:
                        m0 = _f3_method(r)
                        cur = int(page.evaluate("+document.getElementById('method').value"))
                        nxt = (cur + 1) % len(DF_METHODS)
                        page.select_option("#method", str(nxt))
                        _until(f"{n}: page I's F3 on {DF_METHODS[nxt]}", lambda: _f3_method(r) == DF_METHODS[nxt], 8)
                        oa.press(r, "F3", ("Direction",))
                        after = (nxt + 1) % len(DF_METHODS)
                        _until(f"{n}: page I's F3 on {DF_METHODS[after]}", lambda: _f3_method(r) == DF_METHODS[after],
                               6)
                        shown = _wait_page(page, "the web page's METHOD", f"+document.getElementById('method').value "
                                           f"=== {after}", 8)
                        out["method"] = {"was": m0, "web_set": DF_METHODS[nxt], "f3_set": DF_METHODS[after],
                                         "page_follows": bool(shown)}
                        s.confirm(str(out["method"]))
        return True, f"the web DF page on the test source, METHOD shared both ways on both: {res}", res
    except CATCH as e:
        return False, str(e), res
    finally:
        oa.home_both(o)


def t_df_tune_ui(o):
    """On each radio with page I on the test source, the web DF page's own controls pressed in Chromium: a frequency
    typed and Tune (446.0000 MHz on page I's target line), 23.9 MHz refused by the page ('24 to 1766 MHz'), + and -
    a channel, the 70 CM preset chosen, FOLLOW A and Off, each width, AUTO on and off; a click on the spectrum tunes
    there; Other targets: one typed in its row, 'Watch the target too' (the target kept as another), a shift-click on
    the spectrum (a third), OTHER TARGETS on page I, each cleared with its x. Every DF setting put back"""
    res = {}
    try:
        for n, r in _both(o):
            out = res[n] = {}
            with nw._df_on(o, n):
                with _page(r, "/df") as (page, _):
                    _wait_page(page, "page I's settings read", "document.getElementById('band').options.length > 1", 20)
                    with o.step(f"{n}: typed 446 and Tune; 23.9 refused by the page; + and -; the 70 CM preset") as s:
                        nw._dfset(r, "ant", 1)
                        page.fill("#freq", "446")
                        page.click("#go")
                        _until(f"{n}: the target 446 MHz", lambda: nw._df_cfg(r).get("target") == 446000000, 6)
                        time.sleep(1.5)
                        rd = nw._page_i_read(o, r, "page I 446 MHz from the page")
                        page.fill("#freq", "23.9")
                        page.click("#go")
                        time.sleep(1.0)
                        said = page.evaluate("document.body.innerText.indexOf('24 to 1766 MHz') >= 0")
                        t0 = nw._df_cfg(r).get("target")
                        page.click("#up")
                        up = _until(f"{n}: a channel up", lambda: (lambda t: t if t and t > t0 else None)(
                            nw._df_cfg(r).get("target")), 6)
                        page.click("#dn")
                        dn = _until(f"{n}: a channel down", lambda: (lambda t: t if t and t < up else None)(
                            nw._df_cfg(r).get("target")), 6)
                        d = nw._dfj(r)
                        i70 = nw._band_index(d, "70 CM")
                        page.select_option("#band", str(i70))
                        _until(f"{n}: the 70 CM preset", lambda: nw._df_cfg(r).get("band") == i70, 6)
                        out.update(shown_446=nw._page_i_mhz(rd, "446.0000"), refused_23_9=said, step=up - t0,
                                   back=dn == t0, band70=True)
                        if not out["shown_446"] or not said or not out["back"]:
                            raise Refused(f"{n}: {out}")
                        s.confirm(f"446.0000 on page I; 23.9 refused; channel {up - t0} Hz up and back; 70 CM")
                    with o.step(f"{n}: FOLLOW A and Off, each width, AUTO on and off; a click on the spectrum") as s:
                        fol = {}
                        for v in (1, 0):            # A is taken only while the VFO is in the antennas' range
                            page.click(f"#follow button[data-v='{v}']")
                            try:
                                fol[v] = bool(_until(f"{n}: FOLLOW {v}", lambda v=v: nw._df_cfg(r).get("follow") == v
                                                     or None, 4))
                            except Refused:
                                fol[v] = False
                        if not fol[0]:
                            raise Refused(f"{n}: FOLLOW Off from the page not taken ({fol})")
                        nbw = page.evaluate("document.getElementById('bw').options.length")
                        widths = []
                        for i in range(nbw):
                            page.select_option("#bw", str(i))
                            widths.append(bool(_until(f"{n}: width {i}", lambda i=i: nw._df_cfg(r).get("bw") == i
                                                      or None, 6)))
                        page.click("#auto button[data-v='1']")
                        _until(f"{n}: AUTO on", lambda: nw._df_cfg(r).get("auto") == 1 or None, 6)
                        page.click("#auto button[data-v='0']")
                        _until(f"{n}: AUTO off", lambda: nw._df_cfg(r).get("auto") == 0 or None, 6)
                        t1 = nw._df_cfg(r).get("target")
                        # in view first: at 1280x900 the spectrum is drawn at y 1359, and a mouse click off the
                        # window reaches nothing (12-04)
                        page.locator("#spec").scroll_into_view_if_needed()
                        box = page.locator("#spec").bounding_box()
                        page.mouse.click(box["x"] + box["width"] * 0.3, box["y"] + box["height"] / 2)
                        clicked = _until(f"{n}: tuned by a click on the spectrum", lambda: (lambda t: t if t and t != t1
                                                                                         else None)(
                            nw._df_cfg(r).get("target")), 6)
                        out.update(follow=fol, widths=widths, spectrum_click=clicked - t1)
                        if not all(widths):
                            raise Refused(f"{n}: widths {widths}")
                        s.confirm(f"FOLLOW, {nbw} widths, AUTO; the click moved the target {clicked - t1} Hz")
                    with o.step(f"{n}: Other targets: typed, Watch the target too, a shift-click; OTHER TARGETS on "
                                f"page I; each cleared") as s:
                        tgt = nw._df_cfg(r)["target"]
                        page.wait_for_selector("#tgrows input[data-tg='0']", timeout=8000)
                        page.fill("#tgrows input[data-tg='0']", f"{(tgt + 200000) / 1e6:.4f}")
                        page.press("#tgrows input[data-tg='0']", "Enter")
                        # typed to 100 Hz (4 decimals of MHz): the target the spectrum click left is any Hz
                        # (439.538087 MHz, 12-04)
                        _until(f"{n}: target 2 typed", lambda: abs(((nw._df_cfg(r).get("tg") or [{}])[0].get("hz") or 0)
                                                                   - (tgt + 200000)) <= 100 or None, 6)
                        page.click("#tgadd")
                        _until(f"{n}: the target watched too", lambda: tgt in [t.get("hz") for t in
                                                                               nw._df_cfg(r).get("tg", [])] or None, 6)
                        page.locator("#spec").scroll_into_view_if_needed()     # the target rows' typing scrolled
                        # the page's own copy first: a shift-click takes the first slot free IN THE PAGE (freeTg on
                        # its last poll) and needs its spectrum frame (D.sp); the X6200's missed it once (12-04)
                        try:
                            for i in range(2):      # a poll without a frame drops a click; a second one is harmless
                                _wait_page(page, "the page's watched target and spectrum",
                                           "typeof D !== 'undefined' && D && D.sp && freeTg() === 2", 8)
                                box = page.locator("#spec").bounding_box()
                                page.keyboard.down("Shift")
                                page.mouse.click(box["x"] + box["width"] * 0.7, box["y"] + box["height"] / 2)
                                page.keyboard.up("Shift")
                                try:
                                    _until(f"{n}: a third by a shift-click", lambda: all(
                                        t.get("hz") for t in nw._df_cfg(r).get("tg", [])[:3]) or None, 5)
                                    break
                                except Refused:
                                    if i:
                                        raise
                                    out["shift_click_again"] = True
                        except Refused as e:
                            said = page.evaluate("document.getElementById('status').textContent")
                            tgs = page.evaluate("JSON.stringify(D.cfg.tg)")
                            raise Refused(f"{e}; the page said {said!r}, its targets {tgs}") from None
                        hz = [t.get("hz") for t in nw._df_cfg(r).get("tg", [])]
                        time.sleep(1.5)
                        rd = nw._page_i_read(o, r, "page I other targets from the page")
                        shown = oa.ocr_has(rd["caption"], "OTHER TARGETS") or "OTHER TARGETS" in rd["all"].replace("0",
                                                                                                                 "O")
                        for _ in range(3):
                            btn = page.locator("#tgrows button[data-tgclear]")
                            if not btn.count():
                                break
                            btn.first.click()
                            time.sleep(0.8)
                        left = [t.get("hz") for t in nw._df_cfg(r).get("tg", [])]
                        out.update(targets=hz, other_targets_shown=shown, cleared=left)
                        if not shown or any(left):
                            raise Refused(f"{n}: other targets {hz}, OTHER TARGETS shown {shown}, left {left}")
                        s.confirm(f"three targets {hz[:3]}, shown, cleared")
        return True, f"the web DF page's Tune and Other targets pressed on both: {res}", res
    except CATCH as e:
        return False, str(e), res
    finally:
        oa.home_both(o)


def t_df_btgps_card(o):
    """On each radio: the web DF page's GPS card: GET /api/btgps lists the paired devices and the choice (a device or
    Off) and its link's state; the card's list in Chromium holds Off and every paired device, the choice selected;
    the current choice POSTed back as the card's Use sends it: 200 and the choice unchanged (no other device chosen,
    nothing switched off). Read only otherwise: gpsd keeps its source"""
    res = {}
    try:
        for n, r in _both(o):
            out = res[n] = {}
            with o.step(f"{n}: the card's choices as GET /api/btgps; the choice POSTed back unchanged") as s:
                b0 = _get(r, "/api/btgps")
                paired = [x.get("mac") for x in b0.get("paired") or []]
                with _page(r, "/df") as (page, _):
                    _wait_page(page, "the GPS card's list", "document.getElementById('btgps').options.length > 0", 15)
                    opts = page.evaluate("[...document.getElementById('btgps').options].map(o => o.value.toUpperCase())")
                    chosen = page.evaluate("document.getElementById('btgps').value.toUpperCase()")
                st, d = _call(r, "/api/btgps", {"mac": b0.get("mac", "")}, want=None)
                b1 = _get(r, "/api/btgps")
                out.update(paired=len(paired), options=len(opts), chosen_is_choice=chosen == b0.get("mac", ""),
                           state=b0.get("state"), post=st, unchanged=b1.get("mac") == b0.get("mac"))
                if not set(paired).issubset(set(opts)) or "" not in opts:
                    raise Refused(f"{n}: the card offers {len(opts)} choices for {len(paired)} paired devices and Off")
                if not out["chosen_is_choice"] or st != 200 or not out["unchanged"]:
                    raise Refused(f"{n}: {out}")
                s.confirm(f"{len(paired)} paired, Off; the choice {'a device' if b0.get('mac') else 'Off'} "
                          f"({b0.get('state')}) POSTed back {st}, unchanged")
        return True, f"the DF page's Bluetooth GPS card on both: {res}", res
    except CATCH as e:
        return False, str(e), res
    finally:
        oa.home_both(o)


def t_df_kraken(o):
    """With the owner's KrakenSDR and its array on the radio that has it (owner: a known source on the air): page I on
    the Kraken (no test source), GET /api/df: present, connected, five channels, not synthetic; the web DF page in
    Chromium shows its bearings (the bearing line in degrees, the compass), the estimates coming (do.seq moving, the
    gate open at times)"""
    H.owner_gate("hands", "the KrakenSDR's array connected and a known source on the air for real bearings")
    res = {}
    try:
        have = []
        for n, r in _both(o):
            d = nw._dfj(r)
            if d.get("present"):
                have.append(n)
        if not have:
            raise Refused("no KrakenSDR present on either radio (GET /api/df present 0)")
        for n in have:
            r = o.r[n]
            out = res[n] = {}
            with nw._df_on(o, n, synth=False):
                with o.step(f"{n}: page I on the Kraken: five channels, real; the web page's bearings") as s:
                    d = _until(f"{n}: the Kraken's estimates", lambda: (lambda d: d if d.get("connected") and
                                                                        d.get("do") else None)(nw._dfj(r)), 60, 1.0)
                    stt = d.get("st") or {}
                    seq0 = (d.get("do") or {}).get("seq")
                    with _page(r, "/df") as (page, _):
                        _wait_page(page, "a bearing", "/\\d+(\\.\\d)?\\s*\\u00b0/.test(document.getElementById("
                                   "'brg').innerText)", 30)
                        brg = _text(page, "#brg")
                    gates, seqs = 0, set()
                    for _ in range(20):
                        x = nw._dfj(r).get("do") or {}
                        seqs.add(x.get("seq"))
                        gates += 1 if x.get("gate") and x.get("bearing", -1) >= 0 else 0
                        time.sleep(0.5)
                    out.update(nch=stt.get("nch"), synth=stt.get("synth"), seqs=len(seqs), gates=gates, page=brg[:60])
                    if stt.get("nch") != 5 or stt.get("synth") or len(seqs) < 3 or not gates or seq0 is None:
                        raise Refused(f"{n}: {out}")
                    s.confirm(str(out))
        return True, f"the KrakenSDR's bearings on the web page: {res}", res
    except CATCH as e:
        return False, str(e), res
    finally:
        oa.home_both(o)


# ==== System > Display: its cards, the waterfall's colours, the Receiver and Transmitter cards (web-display-page,
#      web-display-waterfall-colours, web-display-receiver-wr12, web-display-transmitter) ====

def _ui_diff(a, b, box):
    import orch_cov_ui as ou
    return ou._diff(a, b, box)


def _param_changed(before, after, want):
    """The params.db names whose value went to want (compared as text)"""
    return [k for k, v in after.items() if str(v) == str(want) and str(before.get(k)) != str(want)]


def _disp_set(r, name, val, theme=None):
    body = {"name": "theme", "theme": theme} if name == "theme" else {"name": name, "val": val}
    return _call(r, "/api/display", body, want=None)


def _disp_read(r, name, want, secs=4.0):
    """GET /api/display's name, waited for up to secs to read want. Up to 2026-12-04 the GUI answered a set "ok" once
    queued (cfg_socket.cpp disp_set -> scheduler_put) and set it on its own thread a moment later, so a GET at once
    could still read the value before (web-display-wr12's x6200 read 0 after a set to 1 that params.db then had). It
    now answers once applied, but for the theme; the palettes keep the wait for a GUI before that"""
    end = time.time() + secs
    got = _get(r, "/api/display").get(name)
    while got != want and time.time() < end:
        time.sleep(0.25)
        got = _get(r, "/api/display").get(name)
    return got


# (card, option, a value other than v, the screen's part it changes on the classic screen or None)
DISPLAY_CARDS = [
    ("Theme", "theme", None, (0, 0, 800, 480)),
    ("S-meter", "smeter_needle", lambda v: 1 - int(v), (365, 0, 628, 62)),      # the S-meter at the top
    ("Waterfall", "wf_speed", lambda v: 1 if int(v) != 1 else 5, None),
    ("On the waterfall", "cluster_column", lambda v: 1 - int(v), (520, 60, 800, 430)),     # cluster_column.c
    ("Backlight", "bright_buttons", lambda v: (int(v) + 1) % 3, None),
    ("Text and info", "buttons_hide", lambda v: 0 if int(v) else 1, (0, 428, 800, 480)),   # the five buttons
]


DISPLAY_SETTLE = {"theme": 6.0, "buttons_hide": 5.0}      # s from the set to the picture
SW_OPT = "wf_center_line"   # the switch the Chromium step flips (Waterfall > Center line)


def t_display_cards(o):
    """On each radio's classic screen: System > Display served; one option of each card set through the page's API
    (Theme, S-meter Needle, Waterfall speed, the cluster column, the button lights, the buttons hidden), each answered
    200, read back by GET /api/display, written to params.db (a row gone to that value after the GUI's 3 s), and,
    where it shows, its part of the screen changing more than the screen moves by itself; each put back. In Chromium
    a switch flipped says 'Applied on the radio' in its row and the radio has it; a change the radio refuses (the
    answer made 409 for the page) says Failed and the control shows the radio's value again"""
    import orch_cable as oc
    res = {}
    try:
        for n, r in _both(o):
            out = res[n] = {}
            with o.step(f"{n}: the page; the classic screen") as s:
                st, html = _web(r, "/display")
                if st != 200 or "dp-grid" not in str(html):
                    raise Refused(f"{n}: GET /display {st}")
                oc.classic(r)
                time.sleep(1.5)
                s.confirm("served; classic")
            for card, name, other, box in DISPLAY_CARDS:
                with o.step(f"{n}: {card}: {name} set, read back, in params.db, on the screen; put back") as s:
                    d0 = _get(r, "/api/display")
                    if name == "theme":
                        v0 = d0.get("theme")
                        v1 = next((t for t in d0.get("themes") or [] if t != v0 and t.lower() != "amber trey"), None)
                        if not v1:
                            raise Refused(f"{n}: only one theme: {d0.get('themes')}")
                    else:
                        v0 = d0.get(name)
                        v1 = other(v0)
                    time.sleep(bench.DB_SETTLE_S)
                    p0 = _params(r)
                    a1 = oa.shot(o, r, f"{name} as found a") if box else None
                    time.sleep(0.6)
                    a2 = oa.shot(o, r, f"{name} as found b") if box else None
                    o.changing += 1
                    try:
                        st1, ans = _disp_set(r, name, v1, theme=v1 if name == "theme" else None)
                        # the theme redraws everything; Hide buttons hides them 3 s after the last touch (the
                        # picture at 1.5 s still had them, 12-04)
                        time.sleep(DISPLAY_SETTLE.get(name, 1.5))
                        d1 = _get(r, "/api/display")
                        b = oa.shot(o, r, f"{name} {v1}") if box else None
                        time.sleep(max(0.0, bench.DB_SETTLE_S - 1.0))
                        p1 = _params(r)
                    finally:
                        _disp_set(r, name, v0, theme=v0 if name == "theme" else None)
                        time.sleep(6.0 if name == "theme" else 1.0)
                        o.changing -= 1
                    got = d1.get("theme" if name == "theme" else name)
                    rows = _param_changed(p0, p1, v1)
                    alone = _ui_diff(a1, a2, box) if box else 0.0
                    moved = _ui_diff(a2, b, box) if box else None
                    back = _get(r, "/api/display").get("theme" if name == "theme" else name)
                    out[name] = {"set": v1, "post": st1, "read": got, "params_rows": rows[:3],
                                 "screen": None if moved is None else (round(alone, 3), round(moved, 3)), "back": back}
                    bad = []
                    if st1 != 200 or str(got) != str(v1):
                        bad.append(f"POST {st1} {_msg(ans)[:60]!r}, read {got!r}")
                    if not rows:
                        bad.append("no params.db row went to it")
                    if box and moved < max(0.01, 2.5 * alone):
                        bad.append(f"its part of the screen changed {moved:.1%}, by itself {alone:.1%}")
                    if str(back) != str(v0):
                        bad.append(f"not back: {back!r} (was {v0!r})")
                    if bad:
                        raise Refused(f"{n}: {card} {name}: {bad}")
                    s.confirm(f"{v0!r} -> {v1!r}: read back, params {rows[:2]}, screen {out[name]['screen']}")
            with o.step(f"{n}: in Chromium: a switch says Applied on the radio; a refused change Failed, the control "
                        f"back") as s:
                d0 = _get(r, "/api/display")
                # a switch row: the S-meter type is two buttons (Bars, Needle); the waterfall's Center line a switch
                v0 = int(d0.get(SW_OPT))
                with _page(r, "/display") as (page, _):
                    _wait_page(page, "the Center line row", f"!!document.getElementById('opt-{SW_OPT}')", 15)
                    try:
                        page.click(f"#row-{SW_OPT} label.sw")
                        applied = _status_text(page, f"#row-{SW_OPT} .rst", 10, r"Applied|Failed")
                        now = int(_get(r, "/api/display").get(SW_OPT))
                    finally:
                        _disp_set(r, SW_OPT, v0)
                    page.reload(wait_until="domcontentloaded")
                    _wait_page(page, "the Center line row", f"!!document.getElementById('opt-{SW_OPT}')", 15)

                    def refuse(route):
                        if route.request.method == "POST":
                            route.fulfill(status=409, content_type="application/json",
                                          body=json.dumps({"status": "error", "msg": "Rejected by the radio (bench)"}))
                        else:
                            route.continue_()
                    page.route("**/api/display", refuse)
                    page.click(f"#row-{SW_OPT} label.sw")
                    failed = _status_text(page, f"#row-{SW_OPT} .rst", 10, r"Failed|Applied")
                    checked = page.evaluate(f"document.getElementById('opt-{SW_OPT}').checked")
                    page.unroute("**/api/display")
                radio = int(_get(r, "/api/display").get(SW_OPT))
                out["browser"] = {"applied": applied.strip(), "took": now == 1 - v0, "failed": failed.strip()[:60],
                                  "control_back": bool(checked) == bool(v0), "radio_kept": radio == v0}
                b = out["browser"]
                if not b["applied"].startswith("Applied on the radio") or not b["took"] or \
                        not b["failed"].startswith("Failed") or not b["control_back"] or not b["radio_kept"]:
                    raise Refused(f"{n}: the page: {b}")
                s.confirm(str(b))
        return True, f"each Display card's option applied, written, shown and put back on both: {res}", res
    except CATCH as e:
        return False, str(e), res
    finally:
        oa.home_both(o)


def _colour_share(path, box, rgb, tol=60):
    """The share of box's pixels within tol of the colour rgb in each channel"""
    from PIL import Image
    im = Image.open(path).convert("RGB").crop(box)
    px = list(im.getdata())
    return sum(1 for p in px if all(abs(p[i] - rgb[i]) <= tol for i in range(3))) / max(1, len(px))


WF_BOX = (0, 175, 800, 400)       # the classic screen's waterfall, between the band plan strip and its scale
SPEC_BOX = (0, 118, 800, 400)     # its spectrum and waterfall: where the trace and its fill are drawn
SPEC_GAIN_PX = 15                  # pixels of the trace's red and the fill's green gained over the picture before


def t_display_colours(o):
    """On each radio's classic screen (the 3D waterfall off for it, it draws in its own colours): the Display page's
    Waterfall colours (wf_palette) set to each of Theme,
    Classic, Gauss, Grey, Fire, Ice and Rainbow (GET /api/display returns each), the waterfall's picture changing
    from one to the next more than it moves by itself; the Trace colour set to red and the Fill colour to green (the
    spectrum filled for it): the spectrum's picture gains that colour; GET returns them; all put back as found (PRE
    too). The floor lifted into the window first, by PRE on and Auto level offset 10 dB: auto levels keep the
    window's bottom at S_MIN or above, and the X6100's floor behind 80 dB of pad lay under it (10 px of red on
    12-07, 1002 red and 8295 green with PRE on, tried by hand; its waterfall every palette's darkest colour)"""
    import orch_cable as oc
    res = {}
    names = ("Theme", "Classic", "Gauss", "Grey", "Fire", "Ice", "Rainbow")
    try:
        for n, r in _both(o):
            out = res[n] = {}
            oc.classic(r)
            time.sleep(1.5)
            d0 = _get(r, "/api/display")
            keep = {k: d0.get(k) for k in ("wf_palette", "spectrum_line_color", "spectrum_fill_color",
                                           "spectrum_filled", "wf_3d", "spectrum_show", "auto_level_offset")}
            pre0 = int(r.state.get("pre") or 0)
            o.changing += 1
            try:
                # the floor lifted first, for the palettes too: behind the 80 dB pad the X6100's waterfall lay all at
                # the bottom of its window, every palette's darkest colour (3 means for 6 palettes, 12-07)
                if not pre0:
                    r.send("set pre 1")
                    r.wait("PRE on", lambda: int(r.state.get("pre") or 0) == 1, 4)
                if float(keep["auto_level_offset"] or 0) < 10:
                    _call(r, "/api/display", {"name": "auto_level_offset", "val": 10})
                    if _disp_read(r, "auto_level_offset", 10) != 10:
                        raise Refused(f"{n}: Auto level offset did not go to 10 dB")
                    time.sleep(3.0)
                with o.step(f"{n}: each of the seven waterfall colours: read back, the waterfall's picture changes") \
                        as s:
                    pics, seen = [], {}
                    if int(keep["wf_3d"] or 0):
                        # The 3D waterfall (WF 3D on) draws in its own colours (wf_3d_colors Strength or Blue), not
                        # the palette: the flat one for the palettes, put back after (the X6100 had it on, 12-04)
                        _call(r, "/api/display", {"name": "wf_3d", "val": 0})
                        if _disp_read(r, "wf_3d", 0) != 0:
                            raise Refused(f"{n}: WF 3D did not go off for the palettes")
                        time.sleep(2.0)
                    a1 = oa.shot(o, r, "waterfall as found a")
                    time.sleep(1.0)
                    a2 = oa.shot(o, r, "waterfall as found b")
                    alone = _ui_diff(a1, a2, WF_BOX)
                    last = a2
                    for i, nm in enumerate(names):
                        if i == int(keep["wf_palette"] or 0):
                            continue
                        _call(r, "/api/display", {"name": "wf_palette", "val": i})
                        got = _disp_read(r, "wf_palette", i)
                        time.sleep(1.5)
                        p = oa.shot(o, r, f"waterfall {nm}")
                        from PIL import Image
                        mean = Image.open(p).convert("RGB").crop(WF_BOX).resize((1, 1)).getpixel((0, 0))
                        seen[nm] = {"read": got, "moved": round(_ui_diff(last, p, WF_BOX), 3), "mean": mean}
                        pics.append(p)
                        last = p
                    out["palettes"] = seen
                    flat_ = [k for k, v in seen.items() if v["read"] != names.index(k)]
                    means = {tuple(v["mean"]) for v in seen.values()}
                    if flat_ or len(means) < len(seen) - 1:
                        raise Refused(f"{n}: palettes read {flat_}; the waterfall's mean colours {len(means)} for "
                                      f"{len(seen)} palettes (by itself it moves {alone:.1%})")
                    s.confirm(f"{len(seen)} palettes read back, {len(means)} different waterfalls")
                with o.step(f"{n}: Trace red, Fill green (filled): the spectrum shows them; read back") as s:
                    if not int(keep["spectrum_show"] or 0):
                        # Display > Spectrum off (the X6100's classic screen had the waterfall alone, 12-04): on for
                        # the colours, put back after; the screen builds again for it
                        _call(r, "/api/display", {"name": "spectrum_show", "val": 1})
                        time.sleep(4.0)
                    b0 = oa.shot(o, r, "spectrum as found")
                    _call(r, "/api/display", {"name": "spectrum_filled", "val": 1})
                    _call(r, "/api/display", {"name": "spectrum_line_color", "val": 0xFF0000})
                    _call(r, "/api/display", {"name": "spectrum_fill_color", "val": 0x00FF00})
                    time.sleep(2.0)
                    d1 = _get(r, "/api/display")
                    b1 = oa.shot(o, r, "spectrum red trace, green fill")
                    red0, red1 = _colour_share(b0, SPEC_BOX, (255, 0, 0)), _colour_share(b1, SPEC_BOX, (255, 0, 0))
                    grn0, grn1 = _colour_share(b0, SPEC_BOX, (0, 255, 0)), _colour_share(b1, SPEC_BOX, (0, 255, 0))
                    out["colours"] = {"line": d1.get("spectrum_line_color"), "fill": d1.get("spectrum_fill_color"),
                                      "red": (round(red0, 4), round(red1, 4)), "green": (round(grn0, 4), round(grn1, 4))}
                    if d1.get("spectrum_line_color") != 0xFF0000 or d1.get("spectrum_fill_color") != 0x00FF00:
                        raise Refused(f"{n}: read back {out['colours']}")
                    # in pixels gained: the colours show where the trace rises over the floor, and a quiet band
                    # gives a few dozen (the X6100 on 20 m: none before, ~45 each after, 12-04)
                    area = (SPEC_BOX[2] - SPEC_BOX[0]) * (SPEC_BOX[3] - SPEC_BOX[1])
                    gained = (round((red1 - red0) * area), round((grn1 - grn0) * area))
                    out["colours"]["gained_px"] = gained
                    if min(gained) < SPEC_GAIN_PX:
                        raise Refused(f"{n}: the spectrum's red {red0:.2%} -> {red1:.2%}, green {grn0:.2%} -> {grn1:.2%} "
                                      f"({gained} px gained, {SPEC_GAIN_PX} wanted)")
                    s.confirm(str(out["colours"]))
            finally:
                for k, v in keep.items():
                    if v is not None:
                        _call(r, "/api/display", {"name": k, "val": int(v)}, want=None)
                if int(r.state.get("pre") or 0) != pre0:
                    r.send(f"set pre {pre0}")
                    r.wait("PRE as found", lambda: int(r.state.get("pre") or 0) == pre0, 4)
                o.changing -= 1
        return True, f"the waterfall's seven colours and the spectrum's trace and fill on both: {res}", res
    except CATCH as e:
        return False, str(e), res
    finally:
        oa.home_both(o)


def t_display_wr12(o):
    """The Display page's Receiver card: on the X6200 GET /api/display has the WR12 switch, the page shows the
    Receiver card, and a toggle through the page's API reads back at once (the radio answers once it has it) and is
    written to params.db, then put back; on the
    X6100 GET has no wr12, a POST of it is refused ('Unknown option') and the page has no Receiver card"""
    res = {}
    try:
        for n, r in _both(o):
            out = res[n] = {}
            with o.step(f"{n}: the Receiver card {'there' if n == 'x6200' else 'not there'}") as s:
                d0 = _get(r, "/api/display")
                with _page(r, "/display") as (page, _):
                    _wait_page(page, "the cards", "document.querySelectorAll('.dp-card').length > 3", 15)
                    card = page.evaluate("[...document.querySelectorAll('.dp-card h3')].some(h => /^Receiver/."
                                         "test(h.innerText))")
                out["card"] = card
                if n == "x6200":
                    if "wr12" not in d0 or not card:
                        raise Refused(f"{n}: wr12 in GET {('wr12' in d0)}, the Receiver card {card}")
                    v0 = int(d0["wr12"])
                    time.sleep(bench.DB_SETTLE_S)
                    p0 = _params(r)
                    try:
                        _call(r, "/api/display", {"name": "wr12", "val": 1 - v0})
                        got = _get(r, "/api/display").get("wr12")      # at once: answered once applied
                        time.sleep(bench.DB_SETTLE_S + 0.5)
                        rows = _param_changed(p0, _params(r), 1 - v0)
                    finally:
                        _call(r, "/api/display", {"name": "wr12", "val": v0}, want=None)
                    out.update(toggled=got, params_rows=rows[:3], back=_get(r, "/api/display").get("wr12"))
                    if got != 1 - v0 or not rows or out["back"] != v0:
                        raise Refused(f"{n}: wr12 {v0} -> {got}, params {rows}, back {out['back']}")
                else:
                    st, d = _call(r, "/api/display", {"name": "wr12", "val": 1}, want=None)
                    out.update(in_get="wr12" in d0, post=(st, _msg(d)[:40]))
                    if "wr12" in d0 or card or st != 409:
                        raise Refused(f"{n}: wr12 in GET {'wr12' in d0}, the Receiver card {card}, POST {st} "
                                      f"{_msg(d)[:60]!r}")
                s.confirm(str(out))
        return True, f"the Receiver card on the X6200 only: {res}", res
    except CATCH as e:
        return False, str(e), res
    finally:
        oa.home_both(o)


TX_LIST = ("# the bench's own list (orch web-display-tx), put back after\n"
           "14.000-14.350\n"
           "7,1-7,2\n")


def t_display_tx(o):
    """On each radio (/mnt/tx_ranges.conf kept aside, put back byte for byte; the TX ranges choice and TX outside ham
    bands never touched): the Display page's Transmitter card: GET /api/tx_ranges reads the own list; an own list
    saved with one good line and one that is no range (POST /api/tx_ranges): the file holds it, the radio read it at
    once and its answer says the ranges taken (1) and the unreadable line (the 3rd); the card in Chromium shows the
    choices Ham bands, South Korea and Own list, TX outside ham bands, and the note of the line not read; the list put
    back and read again"""
    res = {}
    try:
        for n, r in _both(o):
            out = res[n] = {}
            d0 = _get(r, "/api/display")
            keep = (d0.get("tx_ranges"), d0.get("tx_outside_bands"))
            with oa.file_kept(r, "/mnt/tx_ranges.conf"):
                with o.step(f"{n}: an own list with a bad line saved: the file, the radio's count and bad line") as s:
                    g0 = _get(r, "/api/tx_ranges")
                    st, ans = _call(r, "/api/tx_ranges", {"text": TX_LIST})
                    f = oa.ssh(r, "cat /mnt/tx_ranges.conf")
                    out.update(get0=sorted(g0), reply={k: ans.get(k) for k in ("tx_own_count", "tx_own_bad",
                                                                               "tx_own_first_bad", "tx_own_missing")},
                               file=f == TX_LIST)
                    want = {"tx_own_count": 1, "tx_own_bad": 1, "tx_own_first_bad": 3, "tx_own_missing": 0}
                    if "text" not in g0 or out["reply"] != want or not out["file"]:
                        raise Refused(f"{n}: {out}")
                    s.confirm(str(out["reply"]))
                with o.step(f"{n}: the Transmitter card's choices and its note of the line not read") as s:
                    with _page(r, "/display") as (page, _):
                        _wait_page(page, "the Transmitter card", "[...document.querySelectorAll('.dp-card h3')].some("
                                   "h => /^Transmitter/.test(h.innerText))", 15)
                        txt = page.evaluate("(() => { const c = [...document.querySelectorAll('.dp-card')].find(c => "
                                            "/^Transmitter/.test(c.querySelector('h3').innerText)); return c ? "
                                            "c.innerText : ''; })()")
                    words = ("Ham bands", "South Korea", "Own list", "outside")
                    miss = [w for w in words if w.lower() not in txt.lower()]
                    note = bool(re.search(r"\b3(rd)?\b|line 3|third", txt))
                    out["card"] = {"missing": miss, "bad_line_said": note}
                    if miss or not note:
                        raise Refused(f"{n}: the Transmitter card: {out['card']} ({txt[:160]!r})")
                    s.confirm(str(out["card"]))
            import suite_air_a as aa
            aa.cfg_sock(r.host, {"cmd": "tx_ranges_read"})     # the list as found read again by the radio
            d1 = _get(r, "/api/display")
            if (d1.get("tx_ranges"), d1.get("tx_outside_bands")) != keep:
                raise Refused(f"{n}: TX ranges or TX outside ham bands not as found: {keep} -> "
                              f"{(d1.get('tx_ranges'), d1.get('tx_outside_bands'))}")
        return True, f"the Transmitter card's own list saved, read and reported on both: {res}", res
    except CATCH as e:
        return False, str(e), res
    finally:
        oa.home_both(o)


# ==== Operating > Field Ops (web-field-ops-page) ====

FIELD_SECRETS = ("/mnt/field/qrz.conf", "/mnt/field/hota.conf", "/mnt/field/wwff.conf")


def t_field_page(o):
    """On the owner's internet word (the reference lists' download), on each radio (qrz.conf, hota.conf and wwff.conf
    kept in /mnt/bench_backups, put back byte for byte): Operating > Field Ops served; three QRZ Logbook profiles
    (Q1TST..Q3TST with test keys) and the second made active: GET /api/field shows the calls, Set for each key and the
    active one, never a key; a bad call refused; profile 3 cleared; a test HOTA key and WWFF key: Set, never echoed,
    in their files, cleared again; the Files page lists the three files unlinked (403); a test activation log
    downloaded (GET /field/logs/NAME: the ADIF) and deleted; Update the reference lists: the job runs to its end and
    the counts are given"""
    H.owner_gate("internet", "Field Ops' Update downloads the reference lists (about 25 MB)")
    res = {}
    keys = {k: "q9tst" + secrets.token_hex(10) for k in ("q1", "q2", "q3", "hota", "wwff")}
    log_name = "Q9TST-BENCH-FIELD.adi"
    try:
        for n, r in _both(o):
            out = res[n] = {}
            with _kept(r, *FIELD_SECRETS):
                with o.step(f"{n}: QRZ profiles, the active one, HOTA and WWFF keys: Set, never shown; cleared") as s:
                    st, html = _web(r, "/field")
                    d = _call(r, "/api/field/qrz", {"active": 2, "profiles": [
                        {"call": "Q1TST", "key": keys["q1"]}, {"call": "Q2TST", "key": keys["q2"]},
                        {"call": "Q3TST", "key": keys["q3"]}]})[1]
                    bad, _ = _call(r, "/api/field/qrz", {"profiles": [{"call": "Q1 TST", "key": "x"}]}, want=None)
                    d3 = _call(r, "/api/field/qrz", {"remove": 3})[1]
                    _call(r, "/api/field/hota", {"key": keys["hota"]})
                    dw = _call(r, "/api/field/wwff", {"key": keys["wwff"]})[1]
                    g = _get(r, "/api/field")
                    page_text = json.dumps(g) + json.dumps(d) + json.dumps(dw) + str(html)
                    shown = [k for k, v in keys.items() if v in page_text]
                    files = {p: oa.ssh(r, f"cat {p} 2>/dev/null; true") for p in FIELD_SECRETS}
                    in_files = [k for k, v in keys.items() if not any(v in t for t in files.values())]
                    q = d.get("qrz") or {}
                    out.update(page=st, calls=[x.get("call") for x in q.get("profiles", [])], active=q.get("active"),
                               set=[x.get("key") for x in q.get("profiles", [])],
                               after_remove=[x.get("key") for x in (d3.get("qrz") or {}).get("profiles", [])],
                               bad_call=bad, hota=g.get("hota_key"), wwff=g.get("wwff_key"), shown=shown,
                               not_in_files=[k for k in in_files if k != "q3"])
                    if st != 200 or out["calls"] != ["Q1TST", "Q2TST", "Q3TST"] or out["active"] != 2 or \
                            out["set"] != [True, True, True] or out["after_remove"] != [True, True, False]:
                        raise Refused(f"{n}: QRZ profiles: {out}")
                    if bad != 400 or out["hota"] is not True or out["wwff"] is not True or shown or out["not_in_files"]:
                        raise Refused(f"{n}: keys: {out}")
                    for k in ("hota", "wwff"):
                        _call(r, f"/api/field/{k}", {"remove": True})
                    g2 = _get(r, "/api/field")
                    if g2.get("hota_key") or g2.get("wwff_key"):
                        raise Refused(f"{n}: HOTA/WWFF not cleared: {g2.get('hota_key')}, {g2.get('wwff_key')}")
                    _call(r, "/api/field/hota", {"key": keys["hota"]})
                    s.confirm(f"calls {out['calls']}, active 2, profile 3 cleared; HOTA, WWFF Set and cleared; no key "
                              f"shown")
                with o.step(f"{n}: the Files page lists the key files unlinked and refuses them") as s:
                    st, listing = _web(r, "/files/field/")
                    got = {}
                    for p in ("qrz.conf", "hota.conf"):
                        got[p] = (p in str(listing), bool(re.search(rf'href="[^"]*{re.escape(p)}"', str(listing))),
                                  _web(r, f"/files/field/{p}")[0])
                    out["files"] = got
                    if st != 200 or any(not a or b or c != 403 for a, b, c in got.values()):
                        raise Refused(f"{n}: the Files page: {got} (listed, unlinked, 403 wanted)")
                    s.confirm(str(got))
            with o.step(f"{n}: a test activation log downloaded as ADIF and deleted") as s:
                try:
                    _plant_log(r, log_name, "Q8TST")
                    listed = [x.get("name") for x in _get(r, "/api/field").get("logs") or []]
                    st, body = _web(r, f"/field/logs/{log_name}")
                    dl = _call(r, f"/api/field/logs/{log_name}", method="DELETE", want=None)[0]
                    gone = not oa.ssh(r, f"ls /mnt/field/logs/{log_name} 2>/dev/null; true").strip()
                finally:
                    oa.ssh(r, f"rm -f /mnt/field/logs/{log_name}")
                out["log"] = {"listed": log_name in listed, "get": st, "adif": "<CALL:5>Q8TST" in str(body),
                              "delete": dl, "gone": gone}
                if not all((out["log"]["listed"], st == 200, out["log"]["adif"], dl == 200, gone)):
                    raise Refused(f"{n}: the activation log: {out['log']}")
                s.confirm(str(out["log"]))
            with o.step(f"{n}: Update the reference lists: the job to its end, the counts") as s:
                st, d = _call(r, "/api/field/update", want=None)
                if st not in (200, 409):
                    raise Refused(f"{n}: Update answered {st} {_msg(d)[:80]}")
                fin = _until(f"{n}: the reference update's end", lambda: (lambda u: u if not u.get("running") else None)(
                    _get(r, "/api/field").get("update") or {}), 2700, 10)
                refs = _get(r, "/api/field").get("refs")
                out["update"] = {"result": str(fin.get("result"))[:80], "refs": _short(refs, 120)}
                if not str(fin.get("result", "")).startswith("ok") or not refs:
                    raise Refused(f"{n}: the update: {out['update']}")
                s.confirm(str(out["update"]))
        return True, f"Field Ops' keys, logs and reference lists on both: {res}", res
    except CATCH as e:
        return False, str(e), res
    finally:
        oa.home_both(o)


# ==== Operating > Flights and Weather on the web (web-flights-page, web-weather-page) ====

FAR_GRID = "JJ00"               # a locator at 0, 0 (the Gulf of Guinea): no one's station


def _mtime(r, path):
    out = oa.ssh(r, f"date -r {path} +%s 2>/dev/null; true").strip()
    return int(out) if out.isdigit() else None


HIDE_JS = ("Object.defineProperty(document, 'hidden', {configurable: true, get: () => window.__hide === true}); "
           "Object.defineProperty(document, 'visibilityState', {configurable: true, get: () => window.__hide === true "
           "? 'hidden' : 'visible'});")


def _hide(page, on):
    page.evaluate(f"window.__hide = {'true' if on else 'false'}; document.dispatchEvent(new Event('visibilitychange'))")


def _flights_get(r, path):
    """GET /api/flights...: the helper keeps each service's own spacing (adsb.lol 60 s, airplanes.live 30 s) and
    answers 502 'next try in N s' inside it: asked again once its sooner turn comes (web-flights-page's centre ask, 2 s
    after the radio's own, got 'airplanes.live: next try in 26 s; adsb.lol: next try in 56 s', 2026-12-04)"""
    st, d = _web(r, path, timeout=60)
    for _ in range(3):      # the radio's own Flights polls take the turn too (adsb.lol 'next try in 27 s' again after
        waits = [int(w) for w in re.findall(r"next try in (\d+) s", _msg(d))] if st == 502 else []    # the wait)
        if not waits or min(waits) > 70:
            break
        time.sleep(min(waits) + 2)
        st, d = _web(r, path, timeout=60)
    if st != 200:
        raise Refused(f"{r.name}: GET {path}: {st} {_short(d, 140)}")
    return d


def t_flights_page(o):
    """On the owner's internet word, on each radio: Operating > Flights served with its Range and Centre box; GET
    /api/flights answers JSON aircraft round the radio's position; with a Centre locator /tmp/x6100-flights-web.json
    is written anew and the answer is for there; in Chromium the page asks at once, again when its time comes, not
    while it is hidden (its document out of view), and again as soon as it is seen"""
    H.owner_gate("internet", "the web Flights page asks the aircraft services")
    res = {}
    try:
        for n, r in _both(o):
            out = res[n] = {}
            with o.step(f"{n}: the page; the radio's aircraft; a Centre locator's answer, its file written") as s:
                st, html = _web(r, "/flights")
                d = _flights_get(r, "/api/flights?km=100")
                t0 = int(oa.ssh(r, "date +%s").strip())
                time.sleep(2)
                dg = _flights_get(r, f"/api/flights?km=100&grid={FAR_GRID}")
                mt = _mtime(r, "/tmp/x6100-flights-web.json")
                out.update(page=st, ac=len(d.get("ac") or []), where=d.get("where") != dg.get("where"),
                           grid_ac=len(dg.get("ac") or []), file_new=mt is not None and mt >= t0)
                if st != 200 or not all(w in str(html) for w in ("fl-km", "fl-grid")) or "ac" not in d or \
                        "ac" not in dg or not out["where"] or not out["file_new"]:
                    raise Refused(f"{n}: {out}")
                s.confirm(f"{out['ac']} aircraft here, {out['grid_ac']} at {FAR_GRID}; the file written")
            with o.step(f"{n}: the page asks while in view, not while hidden, again when seen") as s:
                asks = []
                with _page(r, "/flights", extra_js=(HIDE_JS,)) as (page, _):
                    page.on("request", lambda q: asks.append(time.time()) if "/api/flights" in q.url else None)
                    page.reload(wait_until="domcontentloaded")
                    _until(f"{n}: the page's first ask", lambda: asks or None, 20)
                    first = len(asks)
                    # its next time runs from the first ANSWER (adsb.lol 60 s, airplanes.live 20 s, an error 60 s), and
                    # the answer can take up to 45 s: hidden till that time has passed, so seen again it is due
                    _until(f"{n}: the page's first answer", lambda: page.evaluate("!fl.busy && fl.next > 0") or None, 60)
                    due = page.evaluate("(fl.next - Date.now()) / 1000")
                    if due > 120:
                        raise Refused(f"{n}: the page's next ask {due:.0f} s away")
                    _hide(page, True)
                    t1 = time.time()
                    time.sleep(max(due, 0) + 8)
                    t2 = time.time()        # before: the ask's request event comes in while _hide's evaluate runs
                    hidden = len([t for t in asks if t1 + 1 < t < t2])
                    _hide(page, False)
                    _until(f"{n}: an ask when seen again", lambda: [t for t in asks if t >= t2] or None, 10)
                out["asks"] = {"first": first, "hidden_s": round(t2 - t1), "while_hidden": hidden, "seen_again": True}
                if hidden:
                    raise Refused(f"{n}: {hidden} asks while the page was hidden")
                s.confirm(str(out["asks"]))
        return True, f"the web Flights page on both: {res}", res
    except CATCH as e:
        return False, str(e), res
    finally:
        oa.home_both(o)


def t_weather_page(o):
    """On the owner's internet word, on each radio: Operating > Weather served with its Place box; GET /api/meteo
    answers the weather where the radio is (now, five days, warnings); with a locator typed the answer is for there
    and /tmp/x6100-meteo-web.json is written; in Chromium the page shows Now and the five days, asks again every 15
    minutes (its schedule), and not while it is hidden"""
    H.owner_gate("internet", "the web Weather page asks the weather services")
    res = {}
    try:
        for n, r in _both(o):
            out = res[n] = {}
            with o.step(f"{n}: the page; the radio's weather; a locator's, its file written") as s:
                st, html = _web(r, "/meteo")
                d = _get(r, "/api/meteo", timeout=60)
                t0 = int(oa.ssh(r, "date +%s").strip())
                time.sleep(2)
                dg = _get(r, f"/api/meteo?grid={FAR_GRID}", timeout=60)
                mt = _mtime(r, "/tmp/x6100-meteo-web.json")
                out.update(page=st, keys=sorted(d)[:12], differs=json.dumps(d, sort_keys=True)[:4000] !=
                           json.dumps(dg, sort_keys=True)[:4000], file_new=mt is not None and mt >= t0,
                           every_15=("schedule(900)" in str(html)))
                if st != 200 or "mt-grid" not in str(html) or not isinstance(d, dict) or not out["differs"] or \
                        not out["file_new"] or not out["every_15"]:
                    raise Refused(f"{n}: {out}")
                s.confirm(f"keys {out['keys'][:6]}; {FAR_GRID}'s differs; the file written; every 15 min")
            with o.step(f"{n}: the page shows Now and five days; no ask while hidden") as s:
                asks = []
                with _page(r, "/meteo", extra_js=(HIDE_JS,)) as (page, _):
                    page.on("request", lambda q: asks.append(time.time()) if "/api/meteo" in q.url else None)
                    page.reload(wait_until="domcontentloaded")
                    _wait_page(page, "Now", "!document.getElementById('mt-now-card').hidden", 60)
                    days = page.evaluate("document.querySelectorAll('#mt-days tr').length")
                    _hide(page, True)
                    t1 = time.time()
                    page.click("#mt-upd")
                    time.sleep(5)
                    hidden = len([t for t in asks if t > t1 + 0.5])
                    _hide(page, False)
                out["page"] = {"days_rows": days, "asks": len(asks), "while_hidden_update": hidden}
                if days < 5:
                    raise Refused(f"{n}: the page shows {days} rows of days")
                s.confirm(str(out["page"]))
        return True, f"the web Weather page on both: {res}", res
    except CATCH as e:
        return False, str(e), res
    finally:
        oa.home_both(o)


# ==== Files > Gallery (web-gallery-page) ====

def _jpeg(path, text):
    from PIL import Image, ImageDraw
    im = Image.new("RGB", (640, 480), (30, 90, 40))
    ImageDraw.Draw(im).text((40, 200), text, fill=(255, 255, 0))
    im.save(path, "JPEG", quality=85)


def _gallery(r, kind=None):
    d = _get(r, "/api/gallery" + (f"?kind={kind}" if kind else ""))
    return d if isinstance(d, list) else json.loads(d)


def t_gallery_page(o):
    """On each radio: Files > Gallery in Chromium: a folder per kind with its count and size as GET /api/gallery
    counts; a JPEG chosen in the SSTV TX folder's upload: converted to PNG in the browser and kept ('saved as ...',
    the file a PNG); a PNG POSTed to the WeFax TX folder: listed; both in a ZIP (GET /api/gallery/zip); both selected
    in All and deleted with one question: gone. Nothing of the test's left"""
    res = {}
    try:
        for n, r in _both(o):
            out = res[n] = {}
            tag = secrets.token_hex(3)
            jpg_name, png_name = f"Q9TST bench {tag}.jpg", f"Q9TST bench {tag}.png"
            wefax_name = f"Q9TST-wefax-{tag}.png"
            tmpd = tempfile.mkdtemp(prefix="bench_gallery_")
            local = os.path.join(tmpd, jpg_name)
            _jpeg(local, f"BENCH {n}")
            try:
                with o.step(f"{n}: the folders' counts and sizes as the API counts") as s:
                    items = _gallery(r)
                    counts = {}
                    for x in items:
                        counts[x["kind"]] = counts.get(x["kind"], 0) + 1
                    with _page(r, "/gallery") as (page, _):
                        _wait_page(page, "the folders", "document.querySelectorAll('#folders a.folder').length > 3", 15)
                        cards = page.evaluate("[...document.querySelectorAll('#folders a.folder')].map(a => "
                                              "[a.getAttribute('href'), a.innerText.replace(/\\s+/g, ' ')])")
                    shown = {h.lstrip("#"): t for h, t in cards}
                    wrong = [k for k, c in counts.items() if k in shown and
                             not re.search(rf"\b{c} files?\b", shown[k])]
                    out.update(counts=counts, folders=len(cards), wrong=wrong)
                    if wrong or len(cards) < 5:
                        raise Refused(f"{n}: the folders say {shown} for the API's {counts}")
                    s.confirm(f"{len(cards)} folders; counts {counts}")
                with o.step(f"{n}: a JPEG uploaded to SSTV TX on the page: a PNG kept; a PNG to WeFax TX") as s:
                    with _page(r, "/gallery#sstv_tx") as (page, _):
                        _wait_page(page, "the SSTV TX folder's upload", "!document.getElementById('upload').hidden", 15)
                        page.set_input_files("#pickfiles", local)
                        said = _wait_page(page, "the upload's end", "(() => { const t = document.getElementById("
                                          "'uploads').innerText; return /saved as|failed/.test(t) ? t : ''; })()", 60)
                    st, d = _upload(r, "/api/wefax/tx_pics", wefax_name, _png(320, 240, tag="bench"), "image/png")
                    sstv = [x["name"] for x in _gallery(r, "sstv_tx")]
                    wefax = [x["name"] for x in _gallery(r, "wefax_tx")]
                    head = oa.ssh(r, f"head -c 8 '/mnt/sstv/tx_pics/{png_name}' | od -An -tx1; true").split()
                    out.update(page_said=said.strip()[-60:], sstv=png_name in sstv, wefax=(st, wefax_name in wefax),
                               png=head[:4] == ["89", "50", "4e", "47"])
                    if "saved as" not in said or not out["sstv"] or not out["png"] or st != 200 or wefax_name not in wefax:
                        raise Refused(f"{n}: the uploads: {out}")
                    s.confirm(f"{said.strip()[-50:]!r}; a PNG; WeFax TX {st}")
                with o.step(f"{n}: both in a ZIP; both selected in All and deleted with one question") as s:
                    q = urllib.parse.urlencode([("items", f"sstv_tx/{png_name}"), ("items", f"wefax_tx/{wefax_name}")])
                    st, z = _web(r, f"/api/gallery/zip?{q}", binary=True, timeout=60)
                    names = zipfile.ZipFile(io.BytesIO(z)).namelist() if st == 200 else []
                    with _page(r, "/gallery#all") as (page, _):
                        asked = _dialogs(page)
                        for nm in (png_name, wefax_name):
                            page.wait_for_selector(f"input.pick[aria-label='Select {nm}']", timeout=15000)
                            page.click(f"input.pick[aria-label='Select {nm}']")
                        page.click("#seldel")
                        _status_text(page, "#status_gallery", 15, r"Deleted|failed")
                    left = [x["name"] for x in _gallery(r) if x["name"] in (png_name, wefax_name)]
                    out.update(zip=sorted(names), questions=len(asked), left=left)
                    if sorted(names) != sorted([f"sstv_tx/{png_name}", f"wefax_tx/{wefax_name}"]) or len(asked) != 1 \
                            or left:
                        raise Refused(f"{n}: ZIP {names}, questions {len(asked)}, left {left}")
                    s.confirm(f"ZIP {sorted(names)}; one question; both gone")
            finally:
                left = [f"{x['kind']}/{x['name']}" for x in _gallery(r) if x["name"] in (png_name, wefax_name)]
                if left:
                    _call(r, "/api/gallery/delete", {"items": left}, want=None)
                try:
                    os.remove(local)
                    os.rmdir(tmpd)
                except OSError:
                    pass
        return True, f"the Gallery's folders, uploads, ZIP and one-question delete on both: {res}", res
    except CATCH as e:
        return False, str(e), res
    finally:
        oa.home_both(o)


# ==== Operating > GhostNet (web-ghostnet-page) ====

GN_CONF_KEYS = ("remind", "remind_min", "nets", "own_on", "own_name", "own_day", "own_time", "own_min", "own_khz",
                "own_mode", "dept", "region", "translate_rx", "translate_tx")


def _kv(text):
    return {k: v for k, _, v in (x.partition("=") for x in text.splitlines() if "=" in x and not x.startswith("#"))}


def t_ghostnet_page(o):
    """On each radio (/mnt/ghostnet.conf and the JS8 app's GhostNet log kept, put back byte for byte): Operating >
    GhostNet served; GET /api/ghostnet: the nets of the next 7 days (UTC and local times, within the week), the
    settings, the regional group, the JS8 messages and stations heard; the same settings POSTed back: ghostnet.conf
    the same in content; the reminder's minutes changed: the file follows, put back; a JS8 message of a test station
    written to the GhostNet log: listed with its station"""
    res = {}
    try:
        for n, r in _both(o):
            out = res[n] = {}
            with oa.file_kept(r, "/mnt/ghostnet.conf", "/mnt/ghostnet_log.txt"):
                with o.step(f"{n}: the page, the week's nets, the settings POSTed back unchanged") as s:
                    st, html = _web(r, "/ghostnet")
                    d = _get(r, "/api/ghostnet")
                    now = time.time()
                    sched = d.get("schedule") or []
                    late = [x for x in sched if not now - 86400 <= x.get("start", 0) <= now + 7 * 86400 + 60]
                    conf = d.get("conf") or {}
                    f0 = _kv(oa.ssh(r, "cat /mnt/ghostnet.conf 2>/dev/null; true"))
                    _call(r, "/api/ghostnet", {k: conf[k] for k in GN_CONF_KEYS if k in conf})
                    f1 = _kv(oa.ssh(r, "cat /mnt/ghostnet.conf"))
                    same = {k: v for k, v in f1.items() if f0.get(k, v) != v}
                    out.update(page=st, nets=len(d.get("nets") or []), windows=len(sched), outside_week=len(late),
                               when=bool(sched and sched[0].get("when")), zone=d.get("zone"), differs=same)
                    if st != 200 or not sched or late or not out["when"] or (f0 and same):
                        raise Refused(f"{n}: {out}")
                    s.confirm(f"{len(sched)} windows this week; the file the same ({len(f1)} keys)")
                with o.step(f"{n}: the reminder's minutes changed: the file follows; put back") as s:
                    m0 = int(conf.get("remind_min", 10))
                    m1 = 11 if m0 != 11 else 12
                    _call(r, "/api/ghostnet", {"remind_min": m1})
                    got = _kv(oa.ssh(r, "cat /mnt/ghostnet.conf")).get("remind_min")
                    _call(r, "/api/ghostnet", {"remind_min": m0})
                    out["remind_min"] = (m0, got)
                    if got != str(m1):
                        raise Refused(f"{n}: remind_min {m1} asked, the file says {got}")
                    s.confirm(f"{m0} -> {got} -> {m0}")
                with o.step(f"{n}: a test JS8 message in the GhostNet log: listed, its station heard") as s:
                    line = f"R\\t{int(time.time())}\\t0\\tQ9TST\\t@GHOSTNET\\t-12\\t7078000\\tQ9TST BENCH MSG\\n"
                    oa.ssh(r, f"printf '{line}' >> /mnt/ghostnet_log.txt")
                    d2 = _get(r, "/api/ghostnet")
                    msg = [m for m in d2.get("messages") or [] if m.get("from") == "Q9TST"]
                    sta = [x for x in d2.get("stations") or [] if x.get("call") == "Q9TST"]
                    out["js8"] = {"message": bool(msg), "station": bool(sta),
                                  "groups": sta[0].get("groups") if sta else None}
                    if not msg or not sta or "@GHOSTNET" not in (sta[0].get("groups") or []):
                        raise Refused(f"{n}: {out['js8']}")
                    s.confirm(str(out["js8"]))
        return True, f"the GhostNet page's week, settings and messages on both: {res}", res
    except CATCH as e:
        return False, str(e), res
    finally:
        oa.home_both(o)


# ==== General: the index and the menu (web-index) ====

MENU_GROUPS = ("General", "Remote", "Apps", "Frequencies", "Operating", "Files", "System")


def t_web_index(o):
    """On each radio: GET / answers the configurator's index with its menu (General, Remote, Apps, Frequencies,
    Operating, Files, System) and the index's cards; every page they link to on the radio answers 200"""
    res = {}
    try:
        for n, r in _both(o):
            out = res[n] = {}
            with o.step(f"{n}: the index, its menu's groups, every page linked answering 200") as s:
                st, html = _web(r, "/")
                text = str(html)
                links = sorted({h for h in re.findall(r'href="(/[^"#?]*)', text) if not h.startswith("/static/")})
                groups = [g for g in MENU_GROUPS if f">{g}<" in text or f"{g}</a>" in text]
                codes = {h: _web(r, h, timeout=20)[0] for h in links}
                bad = {h: c for h, c in codes.items() if c != 200}
                out.update(page=st, groups=groups, links=len(links), bad=bad)
                if st != 200 or len(groups) != len(MENU_GROUPS) or len(links) < 25 or bad:
                    raise Refused(f"{n}: {out}")
                s.confirm(f"{len(links)} pages linked, all 200; groups {groups}")
        return True, f"the index and every page it links to on both: {res}", res
    except CATCH as e:
        return False, str(e), res
    finally:
        oa.home_both(o)


# ==== Operating > Internet radio's favourites (web-iradio-page) ====

def _favs(r):
    return [x.split("\t") for x in oa.ssh(r, "cat /mnt/iradio/favorites.tsv 2>/dev/null; true").splitlines() if x]


def t_iradio_page(o):
    """On each radio (/mnt/iradio/favorites.tsv kept, put back byte for byte): Operating > Internet radio served;
    GET /api/iradio says whether this image plays more than MP3 (ffmpeg on the radio); a test station added (name and
    stream address): in favorites.tsv; renamed: the file follows; moved up: one place earlier in the file; deleted:
    gone"""
    res = {}
    try:
        for n, r in _both(o):
            out = res[n] = {}
            with oa.file_kept(r, "/mnt/iradio/favorites.tsv"):
                with o.step(f"{n}: add, rename, move up, delete a test station: favorites.tsv follows each") as s:
                    st, html = _web(r, "/iradio")
                    d0 = _get(r, "/api/iradio")
                    ff = oa.ssh(r, "[ -x /usr/bin/ffmpeg ] && echo yes || echo no").strip() == "yes"
                    url = f"http://q9tst.example.org/bench-{n}.mp3"
                    st_a, d1 = _call(r, "/api/iradio", {"name": "Q9TST Bench", "url": url, "codec": "MP3",
                                                        "kbps": "128", "cc": ""})
                    f1 = [x[0] for x in _favs(r) if len(x) > 1 and x[1] == url]
                    i = next(x["id"] for x in d1["stations"] if x["url"] == url)
                    _call(r, f"/api/iradio/{i}", {"name": "Q9TST Bench Renamed", "url": url, "codec": "MP3",
                                                  "kbps": "128", "cc": ""}, method="PUT")
                    f2 = [x[0] for x in _favs(r) if len(x) > 1 and x[1] == url]
                    order0 = [x[1] for x in _favs(r)]
                    _call(r, f"/api/iradio/{i}/up")
                    order1 = [x[1] for x in _favs(r)]
                    j = next(x["id"] for x in _get(r, "/api/iradio")["stations"] if x["url"] == url)
                    _call(r, f"/api/iradio/{j}", method="DELETE")
                    f3 = [x for x in _favs(r) if len(x) > 1 and x[1] == url]
                    moved = order1.index(url) == max(0, order0.index(url) - 1)
                    out.update(page=st, every=d0.get("every"), ffmpeg=ff, added=f1, renamed=f2, moved=moved,
                               gone=not f3)
                    if st != 200 or d0.get("every") != ff or f1 != ["Q9TST Bench"] or f2 != ["Q9TST Bench Renamed"] \
                            or not moved or f3:
                        raise Refused(f"{n}: {out}")
                    s.confirm(f"more than MP3: {ff}; added, renamed, moved up, deleted in the file")
        return True, f"the Internet radio page's favourites on both: {res}", res
    except CATCH as e:
        return False, str(e), res
    finally:
        oa.home_both(o)


# ==== System > Keys (web-keys-page) ====

def _hold_key(r, key):
    r.take_control()
    r.send(f"key {key} 1")
    time.sleep(1.5)
    r.send(f"key {key} 0")
    time.sleep(0.8)


def t_keys_page(o):
    """On each radio's classic screen: System > Keys served; GET /api/keys gives the radio's lists (the front keys'
    actions, the hand mic's, the page keys, the USER page, the top and side keys with their press and hold, lock per
    band); FST's hold set to Mute on the page (POST /api/keys): read back at once (the radio answers once it has it),
    and FST held on the radio mutes it, held again unmutes; FST's hold put back as found and read back at once"""
    import orch_cable as oc
    res = {}
    try:
        for n, r in _both(o):
            out = res[n] = {}
            with o.step(f"{n}: the page and its lists") as s:
                st, html = _web(r, "/keys")
                k0 = _get(r, "/api/keys")
                miss = [k for k in ("actions", "mic_actions", "page", "mic", "top", "user", "lock_per_band")
                        if k not in k0]
                fst = next((t for t in k0.get("top") or [] if t.get("id") == "fst"), None)
                mute = [a for a in k0.get("actions") or [] if a[0] == 3]
                out.update(page=st, missing=miss, fst=bool(fst), mute=mute[:1])
                if st != 200 or miss or not fst or not mute:
                    raise Refused(f"{n}: {out}")
                s.confirm(f"lists {sorted(k0)}; Mute is action 3 ({mute[0][1]!r})")
            with o.step(f"{n}: FST's hold Mute: read back; held on the radio: muted, again: not") as s:
                if r.state.get("muted"):
                    raise Refused(f"{n}: muted as found: left alone")
                h0 = fst["hold"]
                oc.classic(r)
                try:
                    _call(r, "/api/keys", {"key": "hold_fst", "val": 3})
                    read = next(t for t in _get(r, "/api/keys")["top"] if t["id"] == "fst")["hold"]
                    _hold_key(r, "FST")
                    on = _until(f"{n}: muted by FST held", lambda: r.state.get("muted") or None, 4, 0.2)
                    _hold_key(r, "FST")
                    off = _until(f"{n}: unmuted by FST held again", lambda: not r.state.get("muted") or None, 4, 0.2)
                finally:
                    if r.state.get("muted"):
                        _hold_key(r, "FST")
                    _call(r, "/api/keys", {"key": "hold_fst", "val": h0}, want=None)
                back = next(t for t in _get(r, "/api/keys")["top"] if t["id"] == "fst")["hold"]
                out.update(read=read, muted=bool(on), unmuted=bool(off), back=back == h0)
                if read != 3 or not out["back"]:
                    raise Refused(f"{n}: {out}")
                s.confirm(f"read {read}; muted and unmuted by FST; back {h0}")
        return True, f"the Keys page's lists and a key's action used on the radio on both: {res}", res
    except CATCH as e:
        return False, str(e), res
    finally:
        oa.home_both(o)


# ==== Operating > Logs (web-logs-page) ====

TEXT_DAY = "2000-01-01.txt"     # a day of the keyboard modes' text log no radio has


def t_logs_page(o):
    """On each radio (Wavelog and WSJT-X UDP quiet, the test QSO taken out after): Operating > Logs served; a test QSO
    logged: in GET /api/logs by day; a field edited (PUT /api/logs/FILE/N, its comment) and back; the QSO exported
    as ADIF (POST /logs/export: the header and its record) and as CSV (its row); the keyboard modes' text log: a test
    day listed (GET /api/textlog), read, downloaded and deleted; the test QSO deleted (POST /api/logs/delete): gone"""
    res = {}
    try:
        for n, r in _both(o):
            out = res[n] = {}
            with nw._qso_quiet(r):
                with o.step(f"{n}: a test QSO in the list, a field edited and back, exported as ADIF and CSV") as s:
                    st, html = _web(r, "/logs")
                    nw._log_qso(r, "Q9TST|59|57|BENCH")
                    q = _until(f"{n}: the test QSO listed", lambda: nw._logs_item(r, "Q9TST"), 10)[-1]
                    path = f"/api/logs/{urllib.parse.quote(q['file'])}/{q['n']}?id={q['id']}"
                    _call(r, path, {"comment": "Q9TST EDIT"}, method="PUT")
                    q2 = nw._logs_item(r, "Q9TST")[-1]
                    _call(r, f"/api/logs/{urllib.parse.quote(q2['file'])}/{q2['n']}?id={q2['id']}", {"comment": ""},
                          method="PUT")
                    q3 = nw._logs_item(r, "Q9TST")[-1]
                    sel = f"{q3['file']}:{q3['id']}"
                    st_a, adi = _form(r, "/logs/export", [("sel", sel), ("fmt", "adi")])
                    st_c, csv_ = _form(r, "/logs/export", [("sel", sel), ("fmt", "csv")])
                    adi, csv_ = adi.decode(errors="replace"), csv_.decode(errors="replace")
                    out.update(page=st, edited=q2.get("comment"), back=q3.get("comment", ""),
                               adif=st_a == 200 and "<eoh>" in adi.lower() and "Q9TST" in adi,
                               csv=st_c == 200 and csv_.splitlines()[0].startswith("QSO_DATE") and "Q9TST" in csv_)
                    if st != 200 or q2.get("comment") != "Q9TST EDIT" or q3.get("comment") or not out["adif"] or \
                            not out["csv"]:
                        raise Refused(f"{n}: {out}")
                    s.confirm(f"edited {q2.get('comment')!r} and back; ADIF and CSV exported")
                with o.step(f"{n}: the text log: a test day listed, read, downloaded, deleted") as s:
                    try:
                        oa.ssh(r, f"mkdir -p /mnt/digi_text; printf 'Q9TST BENCH TEXT\\n' > /mnt/digi_text/{TEXT_DAY}")
                        listed = [f["name"] for f in _get(r, "/api/textlog").get("files") or []]
                        a, body = _web(r, f"/textlog/{TEXT_DAY}")
                        b, dl = _web(r, f"/textlog/{TEXT_DAY}?dl=1")
                        c, _ = _call(r, f"/api/textlog/{TEXT_DAY}", method="DELETE", want=None)
                        gone = TEXT_DAY not in [f["name"] for f in _get(r, "/api/textlog").get("files") or []]
                    finally:
                        oa.ssh(r, f"rm -f /mnt/digi_text/{TEXT_DAY}")
                    out["text"] = {"listed": TEXT_DAY in listed, "read": a == 200 and "Q9TST BENCH TEXT" in str(body),
                                   "download": b == 200 and "Q9TST" in str(dl), "delete": c, "gone": gone}
                    t = out["text"]
                    if not (t["listed"] and t["read"] and t["download"] and c == 200 and gone):
                        raise Refused(f"{n}: the text log: {t}")
                    s.confirm(str(t))
                with o.step(f"{n}: the test QSO deleted from the page's API: gone") as s:
                    q = nw._logs_item(r, "Q9TST")
                    st, d = _call(r, "/api/logs/delete", {"qsos": [{"file": x["file"], "n": x["n"], "id": x["id"]}
                                                                   for x in q]})
                    left = nw._logs_item(r, "Q9TST")
                    out["deleted"] = {"answer": d.get("deleted"), "left": len(left)}
                    if d.get("deleted") != len(q) or left:
                        raise Refused(f"{n}: deleted {d.get('deleted')} of {len(q)}, {len(left)} left")
                    s.confirm(str(out["deleted"]))
        return True, f"the Logs page's QSO edit, export, text log and delete on both: {res}", res
    except CATCH as e:
        return False, str(e), res
    finally:
        oa.home_both(o)


# ==== Frequencies > Memories (web-memories-page) ====

def t_memories_page(o):
    """On each radio: Frequencies > Memories served (the MEM slots, the channels); GET /api/memories gives MEM 1-9;
    MEM 9 set to a test frequency (PUT): read back with its mode, AGC, PRE and ATT; a frequency the radio does not tune
    (60 MHz on the X6100, 1.1 GHz on the X6200) refused 400; MEM 9 put back as found (cleared when it was empty); GET
    /api/channels lists the channels as /mnt/channels.json has them (the Channels app's list)"""
    res = {}
    try:
        for n, r in _both(o):
            out = res[n] = {}
            with o.step(f"{n}: MEM 9 set, read back, a frequency off the radio refused, put back; the channels") as s:
                st, html = _web(r, "/memories")
                slots = _get(r, "/api/memories")["slots"]
                s0 = next(x for x in slots if x["id"] == 9)
                test = {"frequency": 14123000, "mode": "CW", "agc": "FAST", "pre": False, "att": True}
                try:
                    _call(r, "/api/memories/9", test, method="PUT")
                    got = next(x for x in _get(r, "/api/memories")["slots"] if x["id"] == 9)
                    off = 60000000 if n == "x6100" else 1100000000
                    bad, d = _call(r, "/api/memories/9", dict(test, frequency=off), method="PUT", want=None)
                finally:
                    if s0.get("frequency") is None:
                        _call(r, "/api/memories/9", method="DELETE", want=None)
                    else:
                        _call(r, "/api/memories/9", {k: s0[k] for k in ("frequency", "mode", "agc", "pre", "att")},
                              method="PUT", want=None)
                back = next(x for x in _get(r, "/api/memories")["slots"] if x["id"] == 9)
                ch = _get(r, "/api/channels").get("channels") or []
                f = json.loads(oa.ssh(r, "cat /mnt/channels.json 2>/dev/null || echo '{}'") or "{}")
                fnames = [c.get("name") for c in f.get("channels", [])]
                out.update(page=st, slots=[x["id"] for x in slots], set={k: got.get(k) for k in test},
                           off=(bad, _msg(d)[:50]), back=back == s0, channels=len(ch),
                           channels_as_file=[c.get("name") for c in ch] == fnames[:len(ch)])
                if st != 200 or out["slots"] != list(range(1, 10)) or out["set"] != test or bad != 400 or \
                        not out["back"] or not out["channels_as_file"]:
                    raise Refused(f"{n}: {out}")
                s.confirm(f"MEM 9 {out['set']}; {off} Hz refused; back; {len(ch)} channels as the file")
        return True, f"the Memories page's MEM slot and channels on both: {res}", res
    except CATCH as e:
        return False, str(e), res
    finally:
        oa.home_both(o)


# ==== System > SSH (web-ssh-page) ====

def _test_key():
    """A new ed25519 public key made here, its private half thrown away"""
    d = tempfile.mkdtemp(prefix="bench_sshkey_")
    try:
        subprocess.run(["ssh-keygen", "-q", "-t", "ed25519", "-N", "", "-C", "q9tst-bench", "-f",
                        os.path.join(d, "k")], check=True, capture_output=True, timeout=30)
        with open(os.path.join(d, "k.pub")) as f:
            return f.read().strip()
    finally:
        for x in ("k", "k.pub"):
            try:
                os.remove(os.path.join(d, x))
            except OSError:
                pass
        os.rmdir(d)


def t_ssh_page(o):
    """On each radio: System > SSH served; a test public key added (POST /api/ssh/keys): GET /api/ssh lists it with
    its fingerprint, root's authorized_keys has it; the same again refused; the list refused by another site's name
    (403); the key removed (DELETE): gone, authorized_keys as it was"""
    res = {}
    try:
        for n, r in _both(o):
            out = res[n] = {}
            key = _test_key()
            # authorized_keys kept byte for byte too: the bench reaches the radios through it
            with oa.file_kept(r, "/root/.ssh/authorized_keys"), \
                    o.step(f"{n}: a test key added, listed, in authorized_keys; removed: as it was") as s:
                st, html = _web(r, "/ssh")
                lines0 = [x.strip() for x in oa.ssh(r, "cat /root/.ssh/authorized_keys 2>/dev/null; true").splitlines()
                          if x.strip()]
                fp = None
                try:
                    d = _call(r, "/api/ssh/keys", {"key": key})[1]
                    mine = [k for k in d.get("keys") or [] if k.get("comment") == "q9tst-bench"]
                    fp = mine[0]["fingerprint"] if mine else None
                    has = key.split()[1] in oa.ssh(r, "cat /root/.ssh/authorized_keys")
                    dup, _ = _call(r, "/api/ssh/keys", {"key": key}, want=None)
                    other, _ = _web(r, "/api/ssh", host=OTHER_SITE)
                finally:
                    if fp:
                        _call(r, "/api/ssh/keys", {"fingerprint": fp}, method="DELETE", want=None)
                left = [k for k in _get(r, "/api/ssh").get("keys") or [] if k.get("comment") == "q9tst-bench"]
                out.update(page=st, listed=bool(fp), in_file=has, dup=dup, other_site=other, gone=not left,
                           as_was=[x.strip() for x in oa.ssh(r, "cat /root/.ssh/authorized_keys 2>/dev/null; true")
                                   .splitlines() if x.strip()] == lines0)
                if st != 200 or not fp or not has or dup != 400 or other != 403 or left or not out["as_was"]:
                    raise Refused(f"{n}: {out}")
                s.confirm(f"{fp[:20]}... listed, in the file; again 400; another name 403; removed, as it was")
        return True, f"the SSH page's keys on both: {res}", res
    except CATCH as e:
        return False, str(e), res
    finally:
        oa.home_both(o)


# ==== Operating > SVXConnect: its settings, its certificate (web-svx-settings, web-svx-certificate) ====

SVX_CONF = "/mnt/svxconnect/svxconnect.conf"
SVX_TEST = {"callsign": "Q9TST", "email": "q9tst@example.org", "reflector": "reflector.example.org", "port": 5300,
            "switchable": "8, 1745+, 9990", "monitored": "91++", "default_tg": 1745, "lock_on_start": True,
            "linger_seconds": 30, "idle_seconds": 0, "tx_timeout_sec": 120, "roger_beep": True, "location": "BENCH"}


def t_svx_settings(o):
    """On each radio (svxconnect.conf kept, put back byte for byte): Operating > SVXConnect served; the page's Save
    with test values (POST /api/svxconnect: a callsign, an e-mail, a reflector on port 5300, switchable and monitored
    talkgroups with + priorities, Start on, Locked, Linger 30, Idle 0, TX time-out 120, Roger beep, a location):
    svxconnect.conf written whole with each of them; GET reads them back; a TX time-out of 20 refused 400, 33
    talkgroups refused, a Start on that is not switchable refused, the file unchanged by each"""
    res = {}
    try:
        for n, r in _both(o):
            out = res[n] = {}
            with oa.file_kept(r, SVX_CONF):
                with o.step(f"{n}: Save with test values: the file whole, read back; bad values refused") as s:
                    st, html = _web(r, "/svxconnect")
                    d0 = _get(r, "/api/svxconnect")
                    if (d0.get("enroll") or {}).get("running"):
                        raise Refused(f"{n}: a certificate request is running: Save is refused meanwhile")
                    _call(r, "/api/svxconnect", SVX_TEST)
                    text = oa.ssh(r, f"cat {SVX_CONF}")
                    kv = {k.strip(): v.strip() for k, _, v in (x.partition("=") for x in text.splitlines()
                                                                   if "=" in x and not x.startswith("#"))}
                    conf = _get(r, "/api/svxconnect").get("conf") or {}
                    want = {"callsign": "Q9TST", "email": "q9tst@example.org", "reflector": "reflector.example.org",
                            "port": "5300", "switchable": "8, 1745+, 9990", "monitored": "91++", "default_tg": "1745",
                            "lock_on_start": "on", "linger_seconds": "30", "idle_seconds": "0",
                            "tx_timeout_sec": "120", "roger_beep": "on", "location": "BENCH"}
                    wrong = {k: kv.get(k) for k, v in want.items() if kv.get(k) != v}
                    md = _md5(r, SVX_CONF)
                    refused = {}
                    for what, body in (("TX time-out 20", dict(SVX_TEST, tx_timeout_sec=20)),
                                       ("33 talkgroups", dict(SVX_TEST, switchable=", ".join(str(100 + i)
                                                                                         for i in range(33)),
                                                              default_tg=0)),
                                       ("Start on not switchable", dict(SVX_TEST, default_tg=4321))):
                        refused[what] = _call(r, "/api/svxconnect", body, want=None)[0]
                    out.update(page=st, whole=text.startswith("# Written by the radio's web page"), wrong=wrong,
                               read_back=conf.get("tx_timeout_sec") == 120 and conf.get("callsign") == "Q9TST",
                               refused=refused, unchanged=_md5(r, SVX_CONF) == md)
                    if st != 200 or not out["whole"] or wrong or not out["read_back"] or \
                            any(v != 400 for v in refused.values()) or not out["unchanged"]:
                        raise Refused(f"{n}: {out}")
                    s.confirm(f"the file whole with all {len(want)}; refused {refused}")
        return True, f"the SVXConnect page's settings on both: {res}", res
    except CATCH as e:
        return False, str(e), res
    finally:
        oa.home_both(o)


SVX_OWNER = "owner_ok_svx_enroll"
SVX_REMOVE_OWNER = "owner_ok_svx_remove"


def t_svx_certificate(o):
    """At the owner's word (owner_ok_svx_enroll, their own SVXConnect settings saved, a reflector sysop to sign): on
    each radio the page's Request (POST /api/svxconnect/enroll start): without a certificate the key made and the
    request sent, the page's state 'Waiting for the sysop to sign the request' (enroll running, cert request), its
    log (/mnt/app_logs/svxconnect-enroll.txt) written and growing as it asks again every 30 s; Stop: the key and the
    request kept; a new Request carries on with the same key; with a signed one the status shows its validity and
    renewal, and Request checks it with the reflector; Remove (only with owner_ok_svx_remove too): key, request and
    certificate gone"""
    H.owner_gate("internet", "SVXConnect's certificate request goes to the owner's reflector")
    if not os.path.exists(os.path.join(bench.STATE, SVX_OWNER)):
        raise Refused(f"needs the owner's word: a certificate requested from the owner's reflector, which its sysop "
                      f"signs ({SVX_OWNER} not there)")
    res = {}
    try:
        for n, r in _both(o):
            out = res[n] = {}
            d0 = _get(r, "/api/svxconnect")
            c = d0.get("conf") or {}
            if not (d0.get("saved") and c.get("callsign") and c.get("email") and c.get("reflector")):
                raise Refused(f"{n}: the owner's SVXConnect settings are not saved (callsign, e-mail, reflector)")
            keyf = f"/mnt/svxconnect/pki/{c['callsign']}.key"
            cert = d0.get("cert") or {}
            out["start"] = {"status": cert.get("status"), "usable": cert.get("usable")}
            with o.step(f"{n}: Request: running, the log written and growing") as s:
                _call(r, "/api/svxconnect/enroll", {"action": "start"})
                t0 = time.time()
                time.sleep(5)
                d1 = _get(r, "/api/svxconnect")
                l1 = int(oa.ssh(r, "wc -c < /mnt/app_logs/svxconnect-enroll.txt 2>/dev/null || echo 0").strip() or 0)
                if cert.get("usable"):
                    fin = _until(f"{n}: the check with the reflector", lambda: (lambda d: d if not (d.get("enroll") or {})
                                 .get("running") else None)(_get(r, "/api/svxconnect")), 120, 3)
                    c2 = fin.get("cert") or {}
                    out["signed"] = {"status": c2.get("status"), "not_after": c2.get("not_after"),
                                     "renew_at": c2.get("renew_at"), "rc": (fin.get("enroll") or {}).get("rc")}
                    if not c2.get("usable") or not c2.get("not_after") or not c2.get("renew_at"):
                        raise Refused(f"{n}: a signed certificate checked: {out['signed']}")
                    s.confirm(f"signed: {out['signed']}")
                    continue
                time.sleep(max(0.0, t0 + 70 - time.time()))
                l2 = int(oa.ssh(r, "wc -c < /mnt/app_logs/svxconnect-enroll.txt 2>/dev/null || echo 0").strip() or 0)
                d2 = _get(r, "/api/svxconnect")
                out["waiting"] = {"running": (d1.get("enroll") or {}).get("running"),
                                  "request": (d2.get("cert") or {}).get("request"), "log": (l1, l2)}
                if not out["waiting"]["running"] or not out["waiting"]["request"] or not l2 > l1 > 0:
                    raise Refused(f"{n}: waiting for the sysop: {out['waiting']}")
                s.confirm(str(out["waiting"]))
            with o.step(f"{n}: Stop keeps the key and the request; a new Request carries on with the same key") as s:
                k1 = _md5(r, keyf)
                _call(r, "/api/svxconnect/enroll", {"action": "stop"})
                d3 = _get(r, "/api/svxconnect")
                _call(r, "/api/svxconnect/enroll", {"action": "start"})
                time.sleep(5)
                k2 = _md5(r, keyf)
                _call(r, "/api/svxconnect/enroll", {"action": "stop"})
                out["stop"] = {"stopped": not (d3.get("enroll") or {}).get("running"),
                               "request_kept": (d3.get("cert") or {}).get("request"), "same_key": bool(k1) and k1 == k2}
                if not all(out["stop"].values()):
                    raise Refused(f"{n}: {out['stop']}")
                s.confirm(str(out["stop"]))
            if os.path.exists(os.path.join(bench.STATE, SVX_REMOVE_OWNER)):
                with o.step(f"{n}: Remove certificate: key, request and certificate gone") as s:
                    _call(r, "/api/svxconnect/enroll", {"action": "remove"})
                    gone = not oa.ssh(r, f"ls {keyf} 2>/dev/null; true").strip()
                    c4 = _get(r, "/api/svxconnect").get("cert") or {}
                    out["remove"] = {"key_gone": gone, "request": c4.get("request"), "usable": c4.get("usable")}
                    if not gone or c4.get("request") or c4.get("usable"):
                        raise Refused(f"{n}: {out['remove']}")
                    s.confirm(str(out["remove"]))
            else:
                out["remove"] = f"not pressed ({SVX_REMOVE_OWNER} not there: the owner's request kept)"
        return True, f"SVXConnect's certificate request on both: {res}", res
    except CATCH as e:
        return False, str(e), res
    finally:
        for r in o.r.values():
            try:
                if (_get(r, "/api/svxconnect").get("enroll") or {}).get("running"):
                    _call(r, "/api/svxconnect/enroll", {"action": "stop"}, want=None)
            except CATCH:
                pass
        oa.home_both(o)


# ==== Remote > Tailscale (web-tailscale-page) ====

def t_tailscale_page(o):
    """On each radio: Remote > Tailscale served; GET /api/tailscale answers its status (state, its text, Enabled,
    Funnel wanted); the page in Chromium shows the status line as the API says it and Enabled as it is, Log out and
    Funnel there; by another site's name the answer has no login or Funnel link. (Enabled off and on, Log out, the
    login and Funnel themselves are net-ts-off-on's, net-ts-logout's and net-ts-funnel's)"""
    res = {}
    try:
        for n, r in _both(o):
            out = res[n] = {}
            with o.step(f"{n}: the page as the API's status; no links by another name") as s:
                st, html = _web(r, "/tailscale")
                ts = _get(r, "/api/tailscale")
                other = _web(r, "/api/tailscale", host=OTHER_SITE)[1]
                with _page(r, "/tailscale") as (page, _):
                    body = _wait_page(page, "the status line", f"(() => {{ const t = document.body.innerText; return "
                                      f"t.indexOf({json.dumps(str(ts.get('text', '@@')))}) >= 0 ? t : ''; }})()", 20)
                    sw = page.evaluate("(() => { const e = document.querySelector(\"input[type=checkbox]\"); return e ? "
                                       "e.checked : null; })()")
                words = [w for w in ("Log out", "Funnel") if w not in body]
                out.update(page=st, state=ts.get("state"), enabled=ts.get("enabled"), switch=sw, missing=words,
                           other_links=[k for k in ("url", "funnel_url") if isinstance(other, dict) and k in other])
                if st != 200 or "state" not in ts or "enabled" not in ts or words or out["other_links"] or \
                        (sw is not None and bool(sw) != bool(ts.get("enabled"))):
                    raise Refused(f"{n}: {out}")
                s.confirm(f"{ts.get('state')} ({ts.get('text')!r}), Enabled {ts.get('enabled')}")
        return True, f"the Tailscale page's status on both: {res}", res
    except CATCH as e:
        return False, str(e), res
    finally:
        oa.home_both(o)


# ==== System > Time (web-time-page) ====

def _radio_offset(r):
    """The radio's clock against this computer's (s): GET /api/get_time against the middle of the request"""
    from datetime import datetime
    t0 = time.time()
    d = _get(r, "/api/get_time")
    t1 = time.time()
    return datetime.fromisoformat(d["server_time"]).timestamp() - (t0 + t1) / 2


def t_time_page(o):
    """At the owner's word (owner_ok_clock: each radio's clock set from the browser, then by NTP) and on their
    internet word: on each radio System > Time served; GET /api/get_time within 2 s of this computer's clock, GET
    /api/get_timezone the zone /etc/localtime names; the same zone set again (POST /api/set_timezone): 200 and the
    link unchanged, an unknown zone refused 400; in Chromium the page's local and server time and zone shown, its
    'Sync Local Time to Server' sets the radio's clock from the browser's in the radio's zone (within 2 s), then its
    NTP 'Update Time' with pool.ntp.org (within 1 s)"""
    if not os.path.exists(os.path.join(bench.STATE, "owner_ok_clock")):
        raise Refused("needs the owner's word: each radio's clock set from a browser, then by NTP (owner_ok_clock)")
    H.owner_gate("internet", "the Time page's NTP update asks pool.ntp.org")
    res = {}
    try:
        for n, r in _both(o):
            out = res[n] = {}
            with o.step(f"{n}: the clock within 2 s; the zone; the same zone set again; an unknown one refused") as s:
                st, html = _web(r, "/time")
                off = _radio_offset(r)
                zone = _get(r, "/api/get_timezone").get("timezone")
                link0 = oa.ssh(r, "readlink /etc/localtime").strip()
                a = _call(r, "/api/set_timezone", {"timezone": zone}, want=None)[0]
                b = _call(r, "/api/set_timezone", {"timezone": "Mars/Base_Q9TST"}, want=None)[0]
                link1 = oa.ssh(r, "readlink /etc/localtime").strip()
                out.update(page=st, offset_s=round(off, 2), zone=zone, same_zone=a, unknown=b, link_kept=link0 == link1)
                if st != 200 or abs(off) > 2.0 or not zone or a != 200 or b != 400 or link0 != link1:
                    raise Refused(f"{n}: {out}")
                s.confirm(f"{off:+.2f} s, {zone}; set again {a}, unknown {b}")
            with o.step(f"{n}: the page's Sync from the browser (within 2 s), then NTP (within 1 s)") as s:
                with _page(r, "/time") as (page, _):
                    said = _dialogs(page)
                    _wait_page(page, "the server zone shown", f"document.getElementById('server-timezone').innerText"
                               f".indexOf({json.dumps(zone)}) >= 0", 15)
                    page.click("#sync-local-time-btn")
                    _until(f"{n}: the Sync's answer", lambda: [x for x in said if "updated manually" in x] or None, 15)
                    off1 = _radio_offset(r)
                    page.select_option("#ntp-servers", "pool.ntp.org")
                    page.click("#update-time-btn")
                    _until(f"{n}: the NTP update's answer", lambda: [x for x in said if "pool.ntp.org" in x] or None, 40)
                    off2 = _radio_offset(r)
                out["sync"] = {"browser_s": round(off1, 2), "ntp_s": round(off2, 2), "said": [x[:40] for x in said]}
                if abs(off1) > 2.0 or abs(off2) > 1.0 or not any("successfully" in x for x in said):
                    raise Refused(f"{n}: {out['sync']}")
                s.confirm(str(out["sync"]))
        return True, f"the Time page's clock, zone, Sync and NTP on both: {res}", res
    except CATCH as e:
        return False, str(e), res
    finally:
        oa.home_both(o)


# ==== Operating > Zello's account (web-zello-account) ====

ZELLO_FILES = ("/mnt/zello/account.conf", "/mnt/zello/private_key.pem", "/mnt/zello/channels.txt")


def _fake_pem():
    import base64
    body = base64.b64encode(os.urandom(600)).decode()
    return "-----BEGIN PRIVATE KEY-----\n" + "\n".join(body[i:i + 64] for i in range(0, len(body), 64)) + \
        "\n-----END PRIVATE KEY-----"


def t_zello_account(o):
    """On each radio (its Zello account, key and channels kept in /mnt/bench_backups, put back byte for byte after):
    a test account saved on the Zello page (POST /api/zello: user name, password, Issuer, Private Key, two channels):
    GET /api/zello and the page say Set for each and the user name as two characters, never the password, Issuer or
    key; /mnt/zello's account.conf and private_key.pem are root's (readable by root only where the filesystem keeps
    modes; /mnt is FAT on both radios: the mount's mode, as every setting there); none of them in the GUI's
    log, the app logs or the system log; the Files page lists them unlinked and refuses them (403); the Backup carries
    only channels.txt of Zello; 21 channels refused, 20 taken; Clear account: the account and key gone, the
    channels kept"""
    res = {}
    try:
        for n, r in _both(o):
            out = res[n] = {}
            pw, iss, pem = "Q9tst-" + secrets.token_hex(8), "q9tst-issuer-" + secrets.token_hex(6), _fake_pem()
            key_line = pem.splitlines()[1]
            with _kept(r, *ZELLO_FILES):
                with o.step(f"{n}: a test account saved: Set, never shown; root's files; not in the logs") as s:
                    st, html = _web(r, "/zello")
                    _call(r, "/api/zello", {"user": "q9tstbench", "password": pw, "issuer": iss, "private_key": pem,
                                            "channels": ["Q9TST bench one", "Q9TST bench two"]})
                    g = _get(r, "/api/zello")
                    st2, html2 = _web(r, "/zello")
                    blob = json.dumps(g) + str(html2)
                    shown = [w for w, v in (("password", pw), ("issuer", iss), ("key", key_line)) if v in blob]
                    ls = oa.ssh(r, "ls -ln /mnt/zello/account.conf /mnt/zello/private_key.pem 2>&1; true")
                    modes = [x.split()[0] for x in ls.splitlines() if x.startswith("-")]
                    owners = [x.split()[2] for x in ls.splitlines() if x.startswith("-")]
                    # /mnt is FAT: no mode per file, every one the mount's (fmask 0022: -rwxr-xr-x); the server's 0600
                    # holds only on a filesystem that keeps it (both radios' /mnt is vfat, 2026-12-04)
                    fat = "vfat" in oa.ssh(r, "grep ' /mnt ' /proc/mounts; true")
                    want_mode = "-rwxr-xr-x" if fat else "-rw-------"
                    logs = oa.ssh(r, f"grep -l -r -F -e '{pw}' -e '{iss}' /tmp/x6100_log.txt /mnt/app_logs "
                                     f"/var/log 2>/dev/null; true").split()
                    out.update(page=st, user=g.get("user"), set=[g.get(k) for k in ("user_set", "password_set",
                                                                                    "issuer_set", "key_set")],
                               channels=g.get("channels"), shown=shown, modes=modes, owners=owners, in_logs=logs)
                    bad = []
                    if st != 200 or out["set"] != [True, True, True, True] or g.get("user") != "q9…":
                        bad.append(f"Set {out['set']}, user {g.get('user')!r}")
                    if shown:
                        bad.append(f"shown: {shown}")
                    if len(modes) != 2 or any(m != want_mode for m in modes) or any(x != "0" for x in owners):
                        bad.append(f"the files {modes} owned by {owners} (root's, {want_mode} wanted)")
                    if logs:
                        bad.append(f"secrets in {logs}")
                    if bad:
                        raise Refused(f"{n}: {bad}")
                    s.confirm(f"Set x4, user {g.get('user')!r}; {modes}{' (FAT: the mount mode)' if fat else ''}; "
                              f"not in the logs")
                with o.step(f"{n}: Files lists them unlinked, refuses them; the Backup carries channels.txt alone") as s:
                    fst, listing = _web(r, "/files/zello/")
                    got = {p: (p in str(listing), bool(re.search(rf'href="[^"]*{re.escape(p)}"', str(listing))),
                               _web(r, f"/files/zello/{p}")[0]) for p in ("account.conf", "private_key.pem")}
                    members = _backup_members(r, _backup_parts(r))
                    zel = sorted(k for k in members if "zello" in k)
                    leak = [k for k, v in members.items() if pw.encode() in v or iss.encode() in v]
                    out.update(files=got, backup_zello=zel, backup_leak=leak)
                    if fst != 200 or any(not a or b or c != 403 for a, b, c in got.values()) or \
                            zel != ["zello/channels.txt"] or leak:
                        raise Refused(f"{n}: Files {got}, Backup {zel}, leaks {leak}")
                    s.confirm(f"Files {got}; Backup {zel}")
                with o.step(f"{n}: 21 channels refused, 20 taken; Clear account: account and key gone, channels kept") \
                        as s:
                    a = _call(r, "/api/zello", {"channels": [f"Q9TST ch {i}" for i in range(21)]}, want=None)[0]
                    b = _call(r, "/api/zello", {"channels": [f"Q9TST ch {i}" for i in range(20)]}, want=None)[0]
                    c = _call(r, "/api/zello", {"clear": True})[1]
                    left = oa.ssh(r, "ls /mnt/zello 2>/dev/null; true").split()
                    out.update(ch21=a, ch20=b, cleared=[c.get(k) for k in ("user_set", "password_set", "issuer_set",
                                                                           "key_set")],
                               channels_after=len(c.get("channels") or []), files_left=left)
                    if a != 400 or b != 200 or any(out["cleared"]) or out["channels_after"] != 20 or \
                            "account.conf" in left or "private_key.pem" in left:
                        raise Refused(f"{n}: {out}")
                    s.confirm(f"21 {a}, 20 {b}; cleared; {out['channels_after']} channels kept")
        return True, f"the Zello account kept secret, cleared on both: {res}", res
    except CATCH as e:
        return False, str(e), res
    finally:
        oa.home_both(o)


# ---- what each test covers, its rows ----

COVERS = {
    "web-boot-picture": (["boot-picture-upload"], []),
    "web-boot-picture-refused": (["boot-picture-validation"], []),
    "web-own-names": (["own-names-list", "web-network-page"], []),
    "ft8-timeline x6100>x6200": (["ft8-timeline-state"], []),
    "ft8-timeline x6200>x6100": (["ft8-timeline-state"], []),
    "remote-tune-refused": (["panel-ext-tune-refused"], []),
    "remote-ft8-auto-hold": (["panel-ft8-auto-hold"], []),
    "web-panel-tabs": (["panel-page-served", "web-panel-page"], []),
    "web-screen-page": (["screen-page-served", "web-screen-page"], []),
    "web-remote-switch": (["remote-server-switch"], []),
    "remote-admin-first": (["role-admin-first"], []),
    "web-update-upload-refused": ([], ["system-update-bundle-upload", "system-update-web-page"]),
    "web-update-upload": (["system-update-bundle-upload"], []),
    "web-update-check": ([], ["system-update-web-page", "web-update-page"]),
    "web-update-install": (["system-update-web-page", "web-update-page"], []),
    "tci-always": (["tci-ask-always"], []),
    "tci-browser-key x6100>x6200": (["tci-browser-key-no-ask"], []),
    "tci-browser-key x6200>x6100": (["tci-browser-key-no-ask"], []),
    "wl-live-address": (["wavelog-address-for-wavelog"], []),
    "wl-live-cadence": (["wavelog-live-cadence"], []),
    "wl-key": (["wavelog-key-storage-cli"], []),
    "web-bands-page": (["web-bands-page"], []),
    "web-digital-modes-page": (["web-digital-modes-page"], []),
    "web-cluster-page": (["web-cluster-page"], []),
    "web-cw-messages-page": (["web-cw-messages-page"], []),
    "web-delete-undo": (["web-delete-undo"], []),
    "web-df-page": (["web-df-page"], ["web-direction-finder-page"]),
    "web-df-tune-ui": (["web-df-tune-targets"], []),
    "web-df-btgps-card": (["web-df-btgps-card"], []),
    "web-df-kraken": (["web-direction-finder-page"], []),
    "web-display-cards": (["web-display-page"], []),
    "web-display-colours": (["web-display-waterfall-colours"], []),
    "web-display-wr12": (["web-display-receiver-wr12"], []),
    "web-display-tx": (["web-display-transmitter"], []),
    "web-field-page": (["web-field-ops-page"], []),
    "web-flights-page": (["web-flights-page"], []),
    "web-weather-page": (["web-weather-page"], []),
    "web-gallery-page": (["web-gallery-page"], []),
    "web-ghostnet-page": (["web-ghostnet-page"], []),
    "web-index": (["web-index"], []),
    "web-iradio-page": (["web-iradio-page"], []),
    "web-keys-page": (["web-keys-page"], []),
    "web-logs-page": (["web-logs-page"], []),
    "web-memories-page": (["web-memories-page"], []),
    "web-ssh-page": (["web-ssh-page"], []),
    "web-svx-settings": (["web-svx-settings"], []),
    "web-svx-certificate": (["web-svx-certificate"], []),
    "web-tailscale-page": (["web-tailscale-page"], []),
    "web-time-page": (["web-time-page"], []),
    "web-zello-account": (["web-zello-account"], []),
}


def tests(Test, A, B):
    """orch's Test rows of this module"""
    def both_ways(name, role_fmt, what, fn, est):
        return [Test(f"{name} {s}>{l}", role_fmt.format(S=s.upper(), L=l.upper()), what,
                     lambda o, s=s, l=l: fn(o, s, l), est) for s, l in ((A, B), (B, A))]
    return [
        Test("web-boot-picture", "both RX", "Display's Boot picture: an 800x480 PNG uploaded on the card, its size and "
             "date, /mnt/bootlogo.png on DATA, in the Backup; Default removes it", t_boot_picture, 120),
        Test("web-boot-picture-refused", "both RX", "the Boot picture card refuses another size, a non-PNG, damaged, cut "
             "short, interlaced, palette transparency, text and profile chunks, over 2 MB; a hand-copied one reported",
             t_boot_picture_refused, 120),
        Test("web-own-names", "both RX", "System > Network: name, Ethernet, saved WiFi addresses; Other names saved, "
             "used as Host, refused by another site, wildcards/words/suffixes/addresses/nine refused",
             t_own_names, 90),
        *both_ways("ft8-timeline", "{S} TX, {L} TX (the apps' QSO, one at a time)", "FT8's state line: 'in' counting to "
                   "the slot once a second, slot 15000, rep one less a CQ; qso, logged and logged_s after the QSO",
                   t_ft8_timeline, 300),
        Test("remote-tune-refused", "both RX (nothing armed: the TUNE presses refused)", "TUNE refused as PTT: view "
             "only, a no-TX session, control elsewhere, 27.185 MHz, no number; nothing tuned", t_tune_refused, 90),
        Test("remote-ft8-auto-hold", "both RX (nothing on the air)", "the Panel's FT8 AUTO and HOLD pressed in a browser: "
             "the app's switches on and off, nothing keyed", t_ft8_auto_hold, 120),
        Test("web-panel-tabs", "both RX", "/panel served; #ft8 #cw #log #keys #screen open on their tab; its socket's "
             "hello, state and spectrum frames", t_panel_tabs, 90),
        Test("web-screen-page", "both RX", "/remote served; its socket's screen frames by http and https (wss "
             "/ws/remote); raw: JPEG, state and spectrum on 50002 and wss", t_screen_page, 90),
        Test("web-remote-switch", "both RX (each remote off a moment: planned)", "BROWSER REMOTE: /api/remote as "
             "remote.conf, bad values refused, who is watching in Settings > General, off refuses connections, on "
             "takes them", t_remote_switch, 240),
        Test("remote-admin-first", "both RX (the paired browsers away a minute: planned)", "with no browser paired the "
             "first paired is the admin, the second an operator; the paired browsers put back", t_admin_first, 360),
        Test("web-update-upload-refused", "both RX", "System > Update served with its tick boxes; a non-.tar.gz upload "
             "and none refused 400, no job", t_update_upload_refused, 30),
        Test("web-update-upload", "both RX (each radio updated from a file: owner)", "the kept bundle uploaded as a "
             "file: the job ok, x6100-update status names its version (owner_ok_update_install)", t_update_upload,
             2400),
        Test("web-update-check", "both RX", "Check names the newest release and the repository; the page shows it; "
             "nothing installed (internet)", t_update_check, 120),
        Test("web-update-install", "both RX (each radio updated and back: owner)", "Install and Go back from the "
             "page, ending on the version it started on (internet, owner_ok_update_install)", t_update_install, 5400),
        Test("tci-always", "both RX (nothing on the air; GUI restarts planned)", "TCI's Always: kept with address and name, "
             "through a restart, Allow once with a note at sixteen", t_tci_always, 420),
        *both_ways("tci-browser-key", "{S} TX, {L} RX", "a browser's key on TCI: a no-TX key refused unasked; the TX "
                   "key's start keys at once without a question", t_tci_browser_key, 120),
        Test("wl-live-address", "both RX", "Wavelog's live link: the radio's address for Wavelog (https, Tailscale, "
             "network), its posts' cat_url, a typed address, off", t_wl_address, 120),
        Test("wl-live-cadence", "both RX", "the live link's posts: settled 1.5 s, 4 s apart, a minute idle, 429's wait, "
             "the back-off 10-20-40-80-120 s, the page's line", t_wl_cadence, 720),
        Test("wl-key", "both RX", "the Wavelog key: kept, Set only, not on Files or in the Backup; x6100-wavelog "
             "test/stations/sync one line each; Clear stops the upload", t_wl_key, 240),
        Test("web-bands-page", "both RX", "Bands: the list, the region's edges, an overlap with an inactive broadcast "
             "band, 17m's mode changed and back, an overlap refused", t_bands_page, 60),
        Test("web-digital-modes-page", "both RX", "Digital modes: the lists, the band keys' lists, a PSK frequency "
             "added and deleted, WSPR's Hop live", t_digital_modes_page, 60),
        Test("web-cluster-page", "both RX", "Cluster: a server added, Use on a stand-in node (logged in), alerts, the "
             "Link card, APP Cluster's Link key seen on the page", t_cluster_page, 360),
        Test("web-cw-messages-page", "both RX", "CW messages added, edited, 64/65 characters, deleted, each seen in "
             "MSG > CW on the radio", t_cw_messages_page, 180),
        Test("web-delete-undo", "both RX", "Delete's question and Undo back where it was; Undo gone after 20 s; the "
             "logs' deletes say they cannot be undone", t_delete_undo, 150),
        Test("web-df-page", "both RX", "the web DF page on the test source: compass, bearing, band, channels; METHOD "
             "shared with page I both ways", t_df_page, 150),
        Test("web-df-tune-ui", "both RX", "the web DF page's own controls pressed: typed, +/-, preset, FOLLOW, widths, "
             "AUTO, spectrum clicks, other targets", t_df_tune_ui, 240),
        Test("web-df-btgps-card", "both RX", "the DF page's Bluetooth GPS card: the paired devices and the choice, "
             "POSTed back unchanged", t_df_btgps_card, 40),
        Test("web-df-kraken", "both RX (the owner's array and source)", "page I on the KrakenSDR: five real channels, "
             "the estimates and bearings on the web page (hands)", t_df_kraken, 180),
        Test("web-display-cards", "both RX", "Display: an option of each card applied, read back, in params.db, on the "
             "screen, put back; Applied and Failed rows in a browser", t_display_cards, 300),
        Test("web-display-colours", "both RX", "Display: the seven waterfall colours, the trace and fill colours, "
             "read back and seen on the screen", t_display_colours, 180),
        Test("web-display-wr12", "both RX", "Display's Receiver card: WR12 on the X6200 only, toggled and back",
             t_display_wr12, 60),
        Test("web-display-tx", "both RX", "Display's Transmitter card: an own list with a bad line, read at once, its "
             "count and bad line said", t_display_tx, 60),
        Test("web-field-page", "both RX", "Field Ops: QRZ profiles, HOTA and WWFF keys Set only, the Files page, an "
             "activation log, the reference lists' update (internet)", t_field_page, 1500),
        Test("web-flights-page", "both RX", "Flights: aircraft, a Centre locator's file, asks only while in view "
             "(internet)", t_flights_page, 240),
        Test("web-weather-page", "both RX", "Weather: now, five days, a Place's answer and file, every 15 min, not while "
             "hidden (internet)", t_weather_page, 180),
        Test("web-gallery-page", "both RX", "Gallery: folders' counts, a JPEG uploaded as PNG, a WeFax upload, the ZIP, "
             "a multi-select delete with one question", t_gallery_page, 120),
        Test("web-ghostnet-page", "both RX", "GhostNet: the week's nets, the settings back unchanged, a change in the "
             "file, a JS8 message and station", t_ghostnet_page, 60),
        Test("web-index", "both RX", "the index: the menu's groups, every page linked answering 200", t_web_index, 90),
        Test("web-iradio-page", "both RX", "Internet radio: more than MP3 said, a favourite added, renamed, moved up, "
             "deleted in favorites.tsv", t_iradio_page, 40),
        Test("web-keys-page", "both RX", "Keys: the radio's lists, FST's hold Mute used on the radio, put back",
             t_keys_page, 90),
        Test("web-logs-page", "both RX", "Logs: a test QSO edited and back, ADIF and CSV export, the text log, the "
             "QSO deleted", t_logs_page, 90),
        Test("web-memories-page", "both RX", "Memories: MEM 9 set and back, off the radio's frequencies refused, the "
             "channels as the file", t_memories_page, 40),
        Test("web-ssh-page", "both RX", "SSH: a test key added, listed, in authorized_keys, refused twice and by "
             "another name, removed", t_ssh_page, 60),
        Test("web-svx-settings", "both RX", "SVXConnect: Save writes svxconnect.conf whole, bad TX time-out, 33 "
             "talkgroups and Start on refused", t_svx_settings, 40),
        Test("web-svx-certificate", "both RX (the owner's reflector: owner)", "SVXConnect's certificate: Request, "
             "waiting and asking every 30 s, Stop and carry on, a signed one checked (owner_ok_svx_enroll)",
             t_svx_certificate, 300),
        Test("web-tailscale-page", "both RX", "Tailscale: the page as the status API, no links by another name",
             t_tailscale_page, 40),
        Test("web-time-page", "both RX (each clock set: owner)", "Time: the clock and zone, the zone set again, Sync "
             "from the browser, NTP (owner_ok_clock, internet)", t_time_page, 120),
        Test("web-zello-account", "both RX", "Zello's account: Set only, root's files (FAT: the mount's mode), not "
             "in the logs, Files or Backup; 20 channels; Clear", t_zello_account, 90),
    ]
