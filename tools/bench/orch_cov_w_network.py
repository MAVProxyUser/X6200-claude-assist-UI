"""Network, the web pages, Wavelog, Settings > Wireless and the remote: the features no test covered (2026-11-28, the
coverage report's network, remote, web, wavelog and settings-wireless areas), each judged from the radio's own answers:
its web API (port 80, its own name as Host), its remote (the bench's sessions, raw connections with the bench's tokens,
connections marked as from Tailscale Funnel), its logs and files over SSH, the web pages in headless Chromium (their
WebSocket texts recorded, the commands that would touch the radio swallowed where the feature is the page's own), a
stand-in Wavelog on this computer, and pictures of the screen read with tesseract.

The bench reaches the radios over WiFi only, so nothing here changes how a radio reaches the network unless the owner is
at the radio (H.owner_gate("hands")): the WiFi window is opened and read, never pressed; the network name is changed and
put back through the web API by address, the bench's own name looked up again before the test ends; the backup's WiFi
restore, the access point off, WiFi off, another network joined, a cable, a phone, a Tailscale logout, Funnel and the
firmware's step back all wait on the owner's word. A GUI restart is planned (said on the console) and one SSH command
(orch_cov_ui._restart). Nothing here transmits but the tests whose role says TX (the headset-mute PTT, the Bluetooth
headset's button, the FT8 list's decodes), each through the bench's gates at 0.1 W. Test QSOs are Q<digit>TST, taken out
of the day's log after; Wavelog points at the stand-in only, the owner's settings kept aside and put back byte for byte.
Every test ends with both radios on the Sentry's page A (home_both).

SPDX-License-Identifier: LGPL-2.1-or-later
"""
import base64
import contextlib
import csv
import io
import json
import math
import os
import re
import secrets
import shlex
import shutil
import socket
import ssl
import struct
import subprocess
import tempfile
import threading
import time
import urllib.error
import urllib.parse
import urllib.request
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer

import bench
from bench import Refused
import orch_cov_apps as oa

H = None                        # the running orch module (orch.py: orch_cov_w_network.H = sys.modules[__name__])
HERE = os.path.dirname(os.path.abspath(__file__))


def _both(o):
    return [(H.A, o.r[H.A]), (H.B, o.r[H.B])]


def _ip(r):
    return oa._addr(r.host)


def _tok(r, kind="rx"):
    t = bench.load_json(os.path.join(bench.STATE, "tokens.json"), {}).get(r.name, {}).get(kind)
    if not t:
        raise Refused(f"{r.name}: no bench {kind} session (bench.py provision {r.name} {kind})")
    return t


def _short(x, n=200):
    s = x if isinstance(x, str) else json.dumps(x, default=str)
    return s if len(s) <= n else s[:n] + "..."


def _web(r, path, method="GET", body=None, by_ip=False, timeout=20, raw=None, ctype=None, binary=False,
         port=80, host=None):
    """(status, JSON or text, or bytes with binary) of a request to r's web server; Host its own name, or its address
    (by_ip: while it answers to another name), or host. (None, the error) when nothing answered"""
    ip = _ip(r)
    hname = host or (ip if by_ip else r.host)
    h = {"Host": hname}
    data = None
    if body is not None:
        data, h["Content-Type"] = json.dumps(body).encode(), "application/json"
    elif raw is not None:
        data, h["Content-Type"] = raw, ctype or "application/octet-stream"
    if method != "GET":
        h["Origin"] = f"http://{hname}"
    url = f"http://{ip}{'' if port == 80 else f':{port}'}{path}"
    req = urllib.request.Request(url, data=data, headers=h, method=method)
    try:
        with urllib.request.urlopen(req, timeout=timeout) as resp:
            st, b = resp.status, resp.read(64 << 20)
    except urllib.error.HTTPError as e:
        st, b = e.code, e.read(1 << 20)
    except (urllib.error.URLError, OSError) as e:
        return None, f"{type(e).__name__}: {e}"
    if binary:
        return st, b
    text = b.decode(errors="replace")
    try:
        return st, json.loads(text)
    except ValueError:
        return st, text


def _msg(ans):
    """An API answer's reason ({"status":"error","msg":...})"""
    return ans.get("msg", "") if isinstance(ans, dict) else str(ans)[:160]


# ---- raw connections to the remote ----

def _raw(host, tok=None, headers=None, port=50002, screen_off=True):
    """A new connection to the remote; with tok its 'auth' sent first (over Funnel the first text must be it)"""
    from remote_ws import Remote
    c = Remote(host, port, timeout=8, headers=headers)
    if tok:
        c.send(f"auth {tok}")
    if screen_off and port == 50002 and not headers:
        c.send("screen 0")
    return c


def _until(c, pred, secs):
    """The first text from the raw client c that pred takes, or None in secs"""
    end = time.time() + secs
    while time.time() < end:
        t = c.recv(timeout=max(0.05, end - time.time()))
        if t is None:
            if not c.alive:
                return None
            continue
        if pred(t):
            return t
    return None


def _texts(c, secs):
    out, end = [], time.time() + secs
    while time.time() < end:
        t = c.recv(timeout=0.2)
        if t:
            out.append(t)
        elif not c.alive:
            break
    return out


def _role(c, secs=6):
    """The role a connection was given after its auth ('role ROLE TX NAME'): the first word a new one gets is the
    unpaired 'role view 0 -', the answer to auth the one after"""
    return _until(c, lambda t: t.startswith("role ") and t != "role view 0 -", secs)


def _drop(c):
    """The connection gone the way a lost link goes: no close frame, no release of what it held"""
    try:
        c.s.shutdown(socket.SHUT_RDWR)
    except OSError:
        pass
    try:
        c.s.close()
    except OSError:
        pass


def _closed(c, secs):
    """Whether the raw client's connection ended within secs"""
    end = time.time() + secs
    while time.time() < end and c.alive:
        c.recv(timeout=0.2)
    return not c.alive


# ---- the radio's GUI log, a restart, the link lost and back ----

LOGT = re.compile(r"\((\d+(?:\.\d+)?), \+\d+\)")


def _log_mark(r):
    try:
        return int((oa.ssh(r, "wc -c < /tmp/x6100_log.txt 2>/dev/null; true") or "0").split()[0])
    except (ValueError, IndexError):
        return 0


def _log_since(r, mark):
    """The GUI log written since mark (the whole log when it is shorter: a new GUI run)"""
    return oa.ssh(r, f"s=$(wc -c < /tmp/x6100_log.txt); if [ \"$s\" -ge {mark} ]; then tail -c +{mark + 1} "
                     f"/tmp/x6100_log.txt; else cat /tmp/x6100_log.txt; fi", 40)


def _restart(o, n, why, between="true"):
    import orch_cov_ui as ocu
    return ocu._restart(o, n, why, between)


@contextlib.contextmanager
def _silent(o, names, why):
    """The radios' silence planned (the owner's step or the test's own drops their link): not judged as a crash"""
    for n in names:
        o.planned[n] = f"planned: {why}"
    o.changing += 1
    try:
        yield
    finally:
        o.changing -= 1
        for n in names:
            o.planned.pop(n, None)


def _gone(o, n, secs):
    """Until n's remote went silent (its link down): the seconds it took; Refused when it stayed"""
    r, t0 = o.r[n], time.time()
    while time.time() - t0 < secs:
        if r.stale(6.0):
            return time.time() - t0
        time.sleep(1.0)
    raise Refused(f"{n}: its link never went in {secs / 60:.0f} min")


def _back(o, n, why, secs=600):
    """n's remote reachable again (its address looked up afresh now and then), the bench's session connected again
    and control taken"""
    import orch_cable as oc
    r = o.r[n]
    end, last_lookup = time.time() + secs, time.time()
    while True:
        try:
            socket.create_connection((_ip(r), 50002), 4).close()
            break
        except OSError:
            if time.time() > end:
                raise Refused(f"{n}: not back on the network within {secs / 60:.0f} min ({why})")
            if time.time() - last_lookup > 30:
                oa._ADDR.pop(r.host, None)          # a new address from the access point
                last_lookup = time.time()
            time.sleep(5)
    time.sleep(3)
    oc._reconnect(o, n, why)
    r.take_control()


# ---- the owner at the radios ----

def _banner(o, text, radios=None):
    for r in (radios if radios is not None else list(o.r.values())):
        try:
            r.send(("banner " + text)[:100])
        except OSError:
            pass


@contextlib.contextmanager
def _hands(o):
    """The owner's touches at the radios theirs while a step asks for them (own_local: the sync guard does not take
    control back from them), control taken again after"""
    o.own_local += 1
    try:
        yield
    finally:
        o.own_local -= 1
        for r in o.r.values():
            try:
                r.take_control()
            except (Refused, OSError):
                pass


def _owner_wait(o, text, cond, secs, radios=None, every=2.0):
    """text on the radios' banners (again every 20 s: a picture puts the test's own back), cond() polled until it
    gives something true (returned), at most secs"""
    end, said = time.time() + secs, 0.0
    o.st.ev(f"the owner asked: {text}", "radio")
    while time.time() < end:
        if time.time() - said > 20:
            _banner(o, text, radios)
            said = time.time()
        try:
            v = cond()
        except (Refused, OSError, subprocess.SubprocessError, ValueError, KeyError):
            v = None
        if v:
            return v
        time.sleep(every)
    raise Refused(f"not seen within {secs / 60:.0f} min of asking the owner: {text}")


# ---- headless Chromium on the radio's pages ----

# Every text a page's WebSockets send is recorded (window.__sent: [ms, url, text]); __drop.re swallows the ones that
# match (recorded, not sent: what a key would do to the radio, where the feature is what the page sends), __drop.ping
# the page's pings (a stalled link: its pongs never come)
RECORD_JS = r"""
(() => {
  if (window.__sent) return;
  window.__sent = []; window.__ws = []; window.__drop = {re: null, ping: false};
  const send = WebSocket.prototype.send;
  WebSocket.prototype.send = function (d) {
    if (window.__ws.indexOf(this) < 0) window.__ws.push(this);
    if (typeof d === "string") {
      window.__sent.push([Date.now(), String(this.url), d]);
      if (window.__drop.ping && /^ping\b/.test(d)) return;
      if (window.__drop.re && new RegExp(window.__drop.re).test(d)) return;
    }
    return send.call(this, d);
  };
})();
"""
NO_MIC_JS = r"""
(() => { try { if (navigator.mediaDevices) navigator.mediaDevices.getUserMedia = () => new Promise(() => {}); }
         catch (e) {} })();
"""
CHIPS_JS = "() => [...document.querySelectorAll('#hl span.hc')].map(s => [s.className, s.innerText.trim()])"


# The pages _page has open, with the thread that made each: sync Playwright hands a page's events (an alert, a
# confirm, beforeunload) to its handlers only inside a Playwright call on that thread, so a wait in time.sleep never
# saw the Time page's Sync answer (2026-11-29). _pump waits by the newest page of the calling thread when there is one
_OPEN_PAGES = []


def _pump(secs):
    import threading
    me = threading.get_ident()
    page = next((p for p, t in reversed(_OPEN_PAGES) if t == me), None)
    if page is not None:
        try:
            if not page.is_closed():
                page.wait_for_timeout(secs * 1000)
                return
        except Exception:  # noqa: BLE001  (a page closing meanwhile)
            pass
    time.sleep(secs)


@contextlib.contextmanager
def _page(r, path="/panel", kind="rx", https=False, wav=None, mic=True, drop=None, viewport=None, extra_js=(),
          token=True):
    """r's page in headless Chromium: the bench's kind session's key in localStorage (token), its WebSockets
    recorded (RECORD_JS) and drop's texts swallowed from the start; https: the radio's own certificate taken"""
    from playwright.sync_api import sync_playwright
    args = ["--autoplay-policy=no-user-gesture-required"]
    if mic:
        args += ["--use-fake-ui-for-media-stream", "--use-fake-device-for-media-stream"]
    if wav:
        args.append(f"--use-file-for-fake-audio-capture={wav}")
    pw = sync_playwright().start()
    br = pw.chromium.launch(headless=True, args=args)
    try:
        ctx = br.new_context(ignore_https_errors=True, accept_downloads=True,
                             viewport=viewport or {"width": 1280, "height": 900})
        if token:
            tok = _tok(r, kind)
            ctx.add_init_script(f"try{{localStorage.setItem('x6100session','{tok}');"
                                f"localStorage.setItem('x6100name','bench-{kind}')}}catch(e){{}}")
        ctx.add_init_script(RECORD_JS)
        if drop:
            ctx.add_init_script(f"window.__drop && (window.__drop.re = {json.dumps(drop)});")
        for js in extra_js:
            ctx.add_init_script(js)
        page = ctx.new_page()
        import threading
        mine = (page, threading.get_ident())
        _OPEN_PAGES.append(mine)
        page.goto(f"{'https' if https else 'http'}://{r.host}{path}", wait_until="domcontentloaded", timeout=25000)
        page.wait_for_timeout(3000)
        yield page, ctx
    finally:
        try:
            _OPEN_PAGES.remove(mine)
        except (NameError, UnboundLocalError, ValueError):
            pass
        try:
            br.close()
        finally:
            pw.stop()


def _sent(page, since=0, pat=None):
    """The texts the page sent since its ms clock read since (and matching pat)"""
    rows = page.evaluate("window.__sent ? window.__sent.slice() : []")
    rx = re.compile(pat) if pat else None
    return [t for at, _, t in rows if at >= since and (rx is None or rx.search(t))]


def _now(page):
    return page.evaluate("Date.now()")


def _chips(page):
    """The link bar's chips: {first word: (state class, text)}"""
    out = {}
    for cls, text in page.evaluate(CHIPS_JS):
        st = next((c for c in cls.split() if c != "hc"), "")
        out[(text.split() or [""])[0]] = (st, text)
    return out


def _wait_page(page, what, js, secs, every=0.25):
    """Until js (an expression evaluated in the page) is truthy: its value; Refused at secs"""
    end, last = time.time() + secs, None
    while time.time() < end:
        try:
            last = page.evaluate(js)
        except Exception:  # noqa: BLE001  (a page navigating meanwhile)
            last = None
        if last:
            return last
        page.wait_for_timeout(every * 1000)     # not time.sleep: the page's dialogs answered meanwhile
    raise Refused(f"the page: {what} not seen in {secs:.0f} s (last {last!r})")


def _ft8_tab(page):
    """The Panel's FT8 tab chosen (its decode list's buttons, #ft-order, live in it): the Panel opens on Spots since
    the tabbed card came (73ac370c), and a click on a button of a hidden tab waited 30 s and failed (12-05)"""
    page.click('.tabs button[data-tab="ft8"]')
    page.wait_for_selector("#ft-order", state="visible", timeout=5000)


def _text(page, sel):
    try:
        return page.evaluate(f"(() => {{ const e = document.querySelector({json.dumps(sel)}); "
                             f"return e ? e.innerText.replace(/\\s+/g, ' ').trim() : ''; }})()")
    except Exception:  # noqa: BLE001
        return ""


def _in_control(page):
    import orch_cable as oc
    oc._page_control(page)


# ---- test QSOs: kept off the online log and the PC loggers, taken out after ----

QSO_CLEAN_PY = r"""
import glob, os, re, sys, time
keep = set(x for x in sys.argv[1].split(',') if x)
n = 0
pat = re.compile(r'(?i)<call:\d+(?::\w)?>Q\dTST')
for p in glob.glob('/mnt/field/logs/*.adi'):
    # every log file: a test call is never the owner's (Q<digit>TST), and one an earlier test left in yesterday's
    # file (older than the 6 h this looked at) failed every test after it (web-delete-undo, 2026-11-29)
    s = open(p, errors='replace').read()
    h = re.search(r'(?i)<eoh>', s)
    e = h.end() if h else 0
    parts = re.split(r'(?i)(<eor>)', s[e:])
    out, m = [s[:e]], 0
    for i in range(0, len(parts) - 1, 2):
        rec = parts[i] + parts[i + 1]
        if pat.search(rec):
            m += 1
        else:
            out.append(rec)
    out.append(parts[-1] if len(parts) % 2 else '')
    if not m:
        continue
    n += m
    body = ''.join(out)
    if os.path.basename(p) not in keep and not re.search(r'(?i)<eor>', body):
        os.remove(p)
    else:
        open(p + '.tmp', 'w').write(body)
        os.replace(p + '.tmp', p)
left = sum(len(pat.findall(open(p, errors='replace').read())) for p in glob.glob('/mnt/field/logs/*.adi'))
print(n, left)
"""


def _qso_clean(r, logs0):
    """The Q<digit>TST QSOs out of the day's logs (a log file the test made, left empty, removed), the database and
    ft_log.adi too (bench.clean_log); Refused when any is left"""
    b64 = base64.b64encode(QSO_CLEAN_PY.encode()).decode()
    out = oa.ssh(r, f"python3 -c \"import base64,sys;sys.argv=['c','{','.join(logs0)}'];"
                    f"exec(base64.b64decode('{b64}'))\"", 40).split()
    try:
        bench.clean_log(r.host)
    except (Refused, OSError, subprocess.SubprocessError):
        pass
    if len(out) < 2 or out[1] != "0":
        raise Refused(f"{r.name}: test QSOs left in /mnt/field/logs ({out})")
    return int(out[0])


def _day_logs(r):
    return [x for x in oa.ssh(r, "ls /mnt/field/logs 2>/dev/null; true").split() if x.endswith(".adi")]


WL_KEEP = ("/mnt/field/wavelog.conf", "/mnt/field/wavelog.queue", "/mnt/field/wavelog.state",
           "/mnt/field/wavelog.failed.adi", "/mnt/ft8_udp.conf")
QUIET = ("mkdir -p /mnt/field; [ -f /mnt/field/wavelog.conf ] && sed -i 's/^enabled=1/enabled=0/' "
         "/mnt/field/wavelog.conf; [ -f /mnt/ft8_udp.conf ] && sed -i 's/^enabled=1/enabled=0/' "
         "/mnt/ft8_udp.conf; true")


@contextlib.contextmanager
def _qso_quiet(r):
    """Test QSOs logged with Wavelog's upload and the WSJT-X UDP off (both files kept aside, put back after the test
    QSOs are out of the logs: a test QSO left behind would go to the online log)"""
    with oa.file_kept(r, *WL_KEEP):
        logs0 = _day_logs(r)
        oa.ssh(r, QUIET)
        try:
            yield logs0
        finally:
            _qso_clean(r, logs0)


def _log_qso(r, line, secs=6.0):
    """'log LINE' from the bench's session: the radio's answer ('logged ok|no')"""
    from suite_proto import line_after
    t0 = time.time()
    r.send(f"log {line}")
    a = line_after(r, t0, "logged ", secs)
    if a != "logged ok":
        raise Refused(f"{r.name}: 'log {line}' answered {a!r}")
    return t0


def _logs_item(r, call):
    """The Logs page's rows of call (GET /api/logs: file, n, id), newest last"""
    st, d = _web(r, "/api/logs")
    if st != 200 or not isinstance(d, dict):
        raise Refused(f"{r.name}: GET /api/logs {st} {_short(d, 80)}")
    rows = [q for q in d.get("qsos", []) if str(q.get("call", "")).upper() == call]
    return rows


# ---- A Wavelog stand-in on this computer ----

def _mac_ip(r):
    """This computer's address on the way to r"""
    s = socket.socket(socket.AF_INET, socket.SOCK_DGRAM)
    try:
        s.connect((_ip(r), 9))
        return s.getsockname()[0]
    finally:
        s.close()


def _closed_port():
    """A port on this computer nothing listens on"""
    s = socket.socket()
    s.bind(("0.0.0.0", 0))
    p = s.getsockname()[1]
    s.close()
    return p


class _Wavelog:
    """Wavelog's API as the radio's uploader (rootfs/usr/sbin/x6100-wavelog) speaks it, on this computer: version
    and auth (rights rw, r for the read-only key), station_info (the profiles given: [(id, call)]), qso (201 created,
    400 abort 'Duplicate' for a call, band and mode it has, 400 abort for a call in refuse, 401 for any other key).
    silent: every request held 30 s unanswered (past the uploader's 20 s); trickle: an answer begun and dribbled a
    byte every 8 s for a minute (past the web page's 40 s). https: a self-signed certificate of its own"""

    def __init__(self, r, profiles=(), refuse=(), https=False):
        self.key = "q9tstbench" + secrets.token_hex(8)
        self.ro_key = "q9tstreadonly" + secrets.token_hex(6)
        self.profiles = [{"station_id": str(i), "station_profile_name": f"BENCH {i}", "station_callsign": c,
                          "station_gridsquare": "AA00", "station_active": "1"} for i, c in profiles]
        self.refuse = set(refuse)
        self.silent = self.trickle = False
        self.created, self.posts, self.hits, self.lock = [], [], [], threading.Lock()
        self.seen = set()
        mock = self

        class Handler(BaseHTTPRequestHandler):
            protocol_version = "HTTP/1.0"

            def log_message(self, *a):
                pass

            def answer(self, code, obj, ctype="application/json"):
                body = (obj if isinstance(obj, str) else json.dumps(obj)).encode()
                try:
                    self.send_response(code)
                    self.send_header("Content-Type", ctype)
                    self.send_header("Content-Length", str(len(body)))
                    self.end_headers()
                    self.wfile.write(body)
                except OSError:
                    pass

            def held(self):
                if mock.silent:
                    time.sleep(30)
                    return True
                if mock.trickle:
                    try:
                        self.wfile.write(b"HTTP/1.0 200 OK\r\n")
                        for _ in range(8):
                            time.sleep(8)
                            self.wfile.write(b"X")
                            self.wfile.flush()
                    except OSError:
                        pass
                    return True
                return False

            def do_GET(self):
                with mock.lock:
                    mock.hits.append((time.time(), "GET", self.path))
                if self.path == "/ping":
                    return self.answer(200, {"status": "ok"})
                if self.held():
                    return
                m = re.match(r"/index\.php/api/(station_info|auth)/(.+)$", self.path)
                if not m:
                    return self.answer(404, {"status": "failed", "reason": "no such page"})
                key = urllib.parse.unquote(m.group(2))
                if m.group(1) == "auth":
                    if key not in (mock.key, mock.ro_key):
                        return self.answer(401, "<auth><message>Key Invalid</message></auth>", "text/xml")
                    rights = "r" if key == mock.ro_key else "rw"
                    return self.answer(200, f"<auth><status>Valid</status><rights>{rights}</rights></auth>",
                                       "text/xml")
                if key not in (mock.key, mock.ro_key):
                    return self.answer(401, {"status": "failed", "reason": "missing or invalid api key"})
                return self.answer(200, mock.profiles)

            def do_POST(self):
                n = int(self.headers.get("Content-Length") or 0)
                try:
                    body = json.loads(self.rfile.read(n) or b"{}")
                except ValueError:
                    body = {}
                with mock.lock:
                    mock.hits.append((time.time(), "POST", self.path))
                if self.held():
                    return
                key = body.get("key")
                if self.path == "/index.php/api/version":
                    if key not in (mock.key, mock.ro_key):
                        return self.answer(401, {"status": "failed", "reason": "missing or invalid api key"})
                    return self.answer(200, {"status": "ok", "version": "2.0.3-bench"})
                if self.path != "/index.php/api/qso":
                    return self.answer(404, {"status": "failed", "reason": "no such page"})
                if key != mock.key:
                    return self.answer(401, {"status": "failed", "reason": "missing or invalid api key"})
                from suite_proto import adif_records
                recs = adif_records("<eoh>" + str(body.get("string", "")))
                rec = recs[0] if recs else {}
                call = rec.get("CALL", "").upper()
                with mock.lock:
                    mock.posts.append((time.time(), str(body.get("station_profile_id")), rec))
                if call in mock.refuse:
                    return self.answer(400, {"status": "abort",
                                             "messages": [f"{call}: refused by the bench's stand-in"]})
                k = (call, rec.get("BAND", "").lower(), rec.get("MODE", "").upper())
                with mock.lock:
                    if k in mock.seen:
                        return self.answer(400, {"status": "abort", "messages": [f"Duplicate for {call}"]})
                    mock.seen.add(k)
                    mock.created.append((time.time(), str(body.get("station_profile_id")), rec))
                return self.answer(201, {"status": "created", "type": "adif", "string": "1 QSO imported"})

        self.srv = ThreadingHTTPServer(("0.0.0.0", 0), Handler)
        self.srv.daemon_threads = True
        self.https = https
        if https:
            d = tempfile.mkdtemp(prefix="bench_wavelog_")
            key, cert = os.path.join(d, "key.pem"), os.path.join(d, "cert.pem")
            subprocess.run(["openssl", "req", "-x509", "-newkey", "rsa:2048", "-nodes", "-keyout", key, "-out", cert,
                            "-days", "1", "-subj", "/CN=bench-wavelog"], check=True, capture_output=True, timeout=60)
            ctx = ssl.SSLContext(ssl.PROTOCOL_TLS_SERVER)
            ctx.load_cert_chain(cert, key)
            self.srv.socket = ctx.wrap_socket(self.srv.socket, server_side=True)
            shutil.rmtree(d, ignore_errors=True)
        self.port = self.srv.server_address[1]
        self.ip = _mac_ip(r)
        self.url = f"{'https' if https else 'http'}://{self.ip}:{self.port}"
        threading.Thread(target=self.srv.serve_forever, daemon=True).start()

    def calls(self, posts=False):
        with self.lock:
            return [rec.get("CALL", "").upper() for _, _, rec in (self.posts if posts else self.created)]

    def close(self):
        try:
            self.srv.shutdown()
            self.srv.server_close()
        except OSError:
            pass


def _wl_save(r, mock, station, enabled=True, verify=True, url=None, key=None):
    """The web Wavelog page's Save (URL, key, profile, Upload on)"""
    body = {"enabled": enabled, "url": url or mock.url, "key": mock.key if key is None else key,
            "station_id": station, "station_name": "" if station == "auto" else "BENCH", "verify_tls": verify}
    st, ans = _web(r, "/api/wavelog", "POST", body)
    if st != 200:
        raise Refused(f"{r.name}: the Wavelog page's Save: {st} {_msg(ans)}")
    return ans


@contextlib.contextmanager
def _wl_bench(o, r, mock, station):
    """r's Wavelog upload pointed at the stand-in from a clean slate (no queue, no state: only QSOs from now on), the
    WSJT-X UDP off; after: the test QSOs out of the logs, then the owner's Wavelog files put back byte for byte"""
    with oa.file_kept(r, *WL_KEEP):
        logs0 = _day_logs(r)
        oa.ssh(r, "mkdir -p /mnt/field; rm -f /mnt/field/wavelog.queue /mnt/field/wavelog.state "
                  "/mnt/field/wavelog.failed.adi; printf 'enabled=0\\n' > /mnt/field/wavelog.conf; "
                  "chmod 600 /mnt/field/wavelog.conf; [ -f /mnt/ft8_udp.conf ] && "
                  "sed -i 's/^enabled=1/enabled=0/' /mnt/ft8_udp.conf; true")
        reach = oa.ssh(r, "python3 -c \"import ssl,urllib.request as u;print(u.urlopen('%s/ping',timeout=6,"
                          "context=ssl._create_unverified_context()).status)\" 2>&1 | tail -1; true" % mock.url)
        if "200" not in reach:
            raise Refused(f"{r.name} does not reach the stand-in Wavelog on this computer ({mock.url}): "
                          f"{reach.strip()[-90:]!r} (this computer's firewall?)")
        try:
            bench.close_apps(r)             # the remote's log takes the mode from the radio, no app's
            _wl_save(r, mock, station)
            _wl_idle(r)
            yield logs0
        finally:
            _qso_clean(r, logs0)


def _wl_idle(r, secs=20.0):
    """Till no x6100-wavelog runs (twice running): the web server runs one as Upload is saved on ('what waits goes
    now'), and a QSO logged while it runs is sent by it, the GUI's own run finding nothing to say (wl-upload: the
    stand-in's /ping at -0.2 s, the QSO's POST at 1.2 s, the GUI's 'ok' with no message, 12-04)"""
    end, idle = time.time() + secs, 0
    while time.time() < end and idle < 2:
        busy = oa.ssh(r, "ps w | grep -c '[x]6100-wavelog'; true").strip()
        idle = idle + 1 if busy in ("", "0") else 0
        time.sleep(0.5)


def _wl_why(r, mock, t0):
    """What the uploader did since t0, for a message that did not come: the stand-in's requests, the helper's last
    result (wavelog.state), its queue, the conf's enabled and since (no key), the helpers running"""
    with mock.lock:
        hits = [(round(t - t0, 1), m, p.split("?")[0]) for t, m, p in mock.hits if t >= t0 - 30]
    py = ("import json,os\n"
          "def j(p):\n"
          " try: return json.load(open(p))\n"
          " except Exception as e: return repr(e)[:60]\n"
          "st=j('/mnt/field/wavelog.state'); q=j('/mnt/field/wavelog.queue')\n"
          "c=dict(l.strip().split('=',1) for l in open('/mnt/field/wavelog.conf') if '=' in l)\n"
          "import time\n"
          "print(json.dumps({'last': st.get('last') if isinstance(st, dict) else st, 'queue': len(q) if "
          "isinstance(q, list) else q, 'enabled': c.get('enabled'), 'since_ago': int(time.time()) - "
          "int(c.get('since') or 0), 'conf_keys': sorted(k for k in c if k != 'key')}))\n")
    try:
        state = oa.ssh(r, f"python3 -c {shlex.quote(py)} 2>&1 | tail -1; ps w | grep '[x]6100-wavelog' | wc -l")
    except (Refused, OSError, subprocess.SubprocessError) as e:
        state = repr(e)
    return {"hits": hits[-8:], "radio": state.strip()[-400:]}


def _wl_queue(r):
    out = oa.ssh(r, "python3 -c \"import json;print(len(json.load(open('/mnt/field/wavelog.queue'))))\" 2>/dev/null "
                    "|| echo 0")
    try:
        return int(out.split()[-1])
    except (ValueError, IndexError):
        return -1


def _wl_sync(r):
    """The page's Send now: the helper's line"""
    st, ans = _web(r, "/api/wavelog/sync", "POST", {}, timeout=340)
    if st != 200 or not isinstance(ans, dict):
        raise Refused(f"{r.name}: Send now: {st} {_short(ans, 100)}")
    return str(ans.get("result") or "")


def _until_true(what, cond, secs, every=0.5):
    end, last = time.time() + secs, None
    while time.time() < end:
        try:
            last = cond()
        except (Refused, OSError, subprocess.SubprocessError, ValueError, IndexError, KeyError, TypeError):
            last = None
        if last:
            return last
        _pump(every)
    raise Refused(f"{what} not within {secs:.0f} s (last {last!r})")


def _upd(r):
    """GET /api/update as a dict ({} when it did not answer)"""
    st, d = _web(r, "/api/update")
    return d if isinstance(d, dict) else {}


# ==== Settings > Wireless's WiFi window, read and never pressed (settings-wireless-wifi-networks) ====

WIFI_INFO_BOX = (10, 55, 340, 430)      # the window's left column: Status, IP address, Gateway (wifi_window.c INFO_W)
WIFI_LIST_BOX = (320, 55, 795, 430)     # the networks, the connected one marked (*)
# The GUI's digits as tesseract reads them: its zero is slashed (read 8, 9, 4, a, @, g: 10.20.0.30 came out
# '10,.28.8.38', page I's 446.0000 '446.a08@', 2026-11-28 shots), its one a bar
OCR_LIKE = {"0": "0O8@9AGQDB4E", "1": "1IL|", "8": "8B"}


def _ocr_number(want, text):
    """Whether the OCR text has want (an address, a frequency: digits and dots) as the GUI draws it: each digit or
    a lookalike of it, each dot a dot or comma (or two: '10,.20'), spaces between them taken, no digit after it"""
    pat = r"[ \t]*".join("[.,]+" if ch == "." else f"[{re.escape(OCR_LIKE[ch])}]" if ch in OCR_LIKE else
                         re.escape(ch) for ch in want)
    return re.search(pat + r"(?!\d)", text.upper()) is not None


def _addr_seen(addr, text):
    return _ocr_number(addr, text) or re.sub(r"\D", "", addr) in re.sub(r"\D", "", text)


def t_wifi_window(o):
    """On each radio, APP > WiFi opened from the remote ('open 108', the window Settings > Wireless's WIFI opens): its
    left column says Status Connected and the IP address the system has on wlan0 (ip addr), its list shows the
    network the radio is joined to (iw's SSID, compared, never printed) marked (*). It scans as it opens (the window's
    own); no key is pressed in it (its F1 turns WiFi off): closed by the remote's close"""
    res = {}
    try:
        for n, r in _both(o):
            out = res[n] = {}
            with o.step(f"{n}: wlan0's address and network as the system has them") as s:
                m = re.search(r"inet (\d+\.\d+\.\d+\.\d+)", oa.ssh(r, "ip -4 addr show wlan0 2>/dev/null; true"))
                ss = re.search(r"SSID: (.+)", oa.ssh(r, "iw dev wlan0 link 2>/dev/null; true"))
                if not m or not ss:
                    raise Refused(f"{n}: wlan0 has no address or network as the system sees it")
                addr, ssid = m.group(1), ss.group(1).strip()
                out["ssid_len"] = len(ssid)
                s.confirm(f"an address, a network of {len(ssid)} characters")
            with o.step(f"{n}: 'open 108': the WiFi window, Status Connected, the address, the network marked "
                        f"(*)") as s:
                r.take_control()
                if r.state.get("pg") == "G":
                    bench.open_page(r, "A")
                try:
                    r.send("open 108")
                    r.wait("the WiFi window", lambda: oa.win(r) == "WiFi", 10)
                    txt, lst = "", ""
                    for k in range(3):          # the list fills at the scan's end, the address a moment after
                        time.sleep(3.0)
                        p = oa.shot(o, r, f"wifi window {k + 1}")
                        txt = oa.ocr(p, box=WIFI_INFO_BOX, psm=6, scale=3) + "\n" + oa.ocr(p, psm=11)
                        lst = oa.ocr(p, box=WIFI_LIST_BOX, psm=6, scale=2) + "\n" + oa.ocr(p, box=WIFI_LIST_BOX,
                                                                                       psm=6, stretch=True)
                        if (oa.ocr_has(txt, "Connected") and _addr_seen(addr, txt)
                                and oa.squash(ssid) in oa.squash(lst)):
                            break
                    out.update(connected=oa.ocr_has(txt, "Connected"), address=_addr_seen(addr, txt),
                               network=oa.squash(ssid) in oa.squash(lst), marked="(*)" in lst or "(+)" in lst)
                finally:
                    bench.close_apps(r)
                bad = [k for k in ("connected", "address", "network") if not out[k]]
                if bad:
                    raise Refused(f"{n}: the WiFi window did not show {bad} ({_short(' '.join(txt.split()), 100)!r})")
                s.confirm(f"Connected, the address, the network{' marked (*)' if out['marked'] else ''}")
        return True, f"the WiFi window on both read: {res}", res
    except (Refused, ConnectionError, OSError, subprocess.SubprocessError) as e:
        return False, f"{type(e).__name__}: {e}" if not isinstance(e, Refused) else str(e), res
    finally:
        oa.home_both(o)


# ==== The network name (hostname-change) ====

BAD_NAMES = ["a_b", "x" * 33, "-ab", "ab-", "a b", ""]


def _resolves(name, secs):
    """name's IPv4 address as this computer finds it (mDNS for .local) within secs, or None"""
    end = time.time() + secs
    while time.time() < end:
        got = {}

        def look():
            try:
                got["a"] = socket.getaddrinfo(name, 80, socket.AF_INET)[0][4][0]
            except OSError:
                pass
        th = threading.Thread(target=look, daemon=True)
        th.start()
        th.join(6)
        if got.get("a"):
            return got["a"]
        time.sleep(1.5)
    return None


def _name_set(r, name):
    """POST /api/hostname by the radio's address (its name changes under it), three tries"""
    last = None
    for _ in range(3):
        st, ans = _web(r, "/api/hostname", "POST", {"name": name}, by_ip=True, timeout=40)
        if st == 200 and isinstance(ans, dict) and ans.get("name") == name:
            return ans
        last = (st, ans)
        time.sleep(2)
    raise Refused(f"{r.name}: the name {name!r} not taken: {last}")


def t_hostname(o):
    """On each radio in turn, the web Network page's NETWORK NAME (POST /api/hostname, sent by the radio's address):
    'a_b', 33 characters, a leading or trailing '-', a space and nothing refused (400, the reason), the name the same;
    NAME-test taken at once (GET /api/hostname, its own names <name-test>.local), <name-test>.local found from this
    computer within 20 s at the radio's address; the name as found put back and the bench's own name found again;
    /mnt/hostname.conf put back byte for byte. A radio on Tailscale is renamed on the tailnet too: the owner's word on
    the internet session first"""
    # beyond the kind's word (the lead, 2026-11-28): this test's own risk needs the owner's own file
    if not os.path.exists(os.path.join(bench.STATE, "owner_ok_hostname")):
        raise Refused("needs the owner's word: each radio renamed for a minute (the bench reaches it by its name: a failed put-back loses it till fixed by its address) (owner_ok_hostname not there)")
    res = {}
    try:
        for n, r in _both(o):
            st, ts = _web(r, "/api/tailscale")
            if isinstance(ts, dict) and ts.get("state") == "running":
                H.owner_gate("internet", f"{n} is on Tailscale: renaming it renames it on the tailnet for a minute")
        for n, r in _both(o):
            out = res[n] = {}
            ip = _ip(r)
            with o.step(f"{n}: the name as found; six bad names refused, nothing changed") as s:
                st, d = _web(r, "/api/hostname", by_ip=True)
                if st != 200 or not isinstance(d, dict) or not d.get("name"):
                    raise Refused(f"{n}: GET /api/hostname {st} {_short(d, 80)}")
                name0 = d["name"]
                out["name"] = name0
                bad = []
                for b in BAD_NAMES:
                    st, ans = _web(r, "/api/hostname", "POST", {"name": b}, by_ip=True)
                    if st != 400 or "Letters, digits" not in _msg(ans):
                        bad.append(f"{b[:8]!r}: {st} {_msg(ans)[:50]!r}")
                st, d2 = _web(r, "/api/hostname", by_ip=True)
                if bad:
                    raise Refused(f"{n}: bad names not refused with the reason: {bad}")
                if not isinstance(d2, dict) or d2.get("name") != name0:
                    raise Refused(f"{n}: the name changed after refusals: {name0!r} -> {_short(d2, 60)}")
                s.confirm(f"{len(BAD_NAMES)} refused, still {name0!r}")
            new = name0[:27] + "-test"
            with oa.file_kept(r, "/mnt/hostname.conf"):
                with _silent(o, [n], "its network name changed for the hostname test"):
                    try:
                        with o.step(f"{n}: renamed {new!r}: taken at once, {new}.local found at its address") as s:
                            t0 = time.time()
                            _name_set(r, new)
                            st, own = _web(r, "/api/own_names", by_ip=True)
                            names = own.get("names", []) if isinstance(own, dict) else []
                            got = _resolves(f"{new}.local", 20)
                            out.update(own_names=names[:1], found=got == ip, found_s=round(time.time() - t0, 1))
                            if not names or names[0] != f"{new.lower()}.local":
                                raise Refused(f"{n}: its own names after the rename: {names[:2]}")
                            if got != ip:
                                raise Refused(f"{n}: {new}.local found as {got} within 20 s (the radio is at its "
                                              f"address)")
                            s.confirm(f"{new}.local found in {out['found_s']} s")
                    finally:
                        with o.step(f"{n}: the name {name0!r} put back, the bench's own name found again") as s:
                            try:
                                _name_set(r, name0)
                            except Refused:
                                # the web page did not answer: the radio's own tool by its address (no host key kept)
                                subprocess.run(["ssh", "-4", "-o", "BatchMode=yes", "-o", "ConnectTimeout=8", "-o",
                                                "StrictHostKeyChecking=no", "-o", "UserKnownHostsFile=/dev/null",
                                                f"root@{ip}", f"x6100-hostname set {name0}"], capture_output=True,
                                               timeout=60)
                            back = _resolves(r.host, 40)
                            out["back"] = back == ip
                            if back != ip:
                                raise Refused(f"{n}: {r.host} not found again after the name was put back ({back})")
                            s.confirm(f"{r.host} found again")
            with o.step(f"{n}: after: the running name and /mnt/hostname.conf as found") as s:
                now = oa.ssh(r, "hostname").strip()
                if now != name0:
                    raise Refused(f"{n}: the running name is {now!r}, not {name0!r}")
                s.confirm(now)
        return True, f"the network name refused bad names, took a new one and announced it, and was put back: {res}", \
            res
    except (Refused, ConnectionError, OSError, subprocess.SubprocessError) as e:
        return False, f"{type(e).__name__}: {e}" if not isinstance(e, Refused) else str(e), res
    finally:
        oa.home_both(o)


# ==== The clock from NTP (network-ntp-clock) ====

# The system clock and the clock chip (the PCF8563, /dev/rtc1 as rootfs/usr/sbin/x6100-rtc has it) read at once. The
# radios' kernels have no /sys/class/rtc/*/since_epoch (no RTC sysfs: 2026-11-28 'the clocks not read'): the chip is
# read as x6100-rtc reads it, RTC_RD_TIME, opened read only (a moment's EBUSY while another reads it waited out)
RTC_READ_PY = r"""
import calendar, fcntl, os, struct, time
fd, err = None, None
for k in range(20):
    try:
        fd = os.open("/dev/rtc1", os.O_RDONLY)
        break
    except OSError as e:
        err = e
        time.sleep(0.1)
if fd is None:
    print("ERR", err)
else:
    try:
        t = time.time()
        b = struct.unpack("9i", fcntl.ioctl(fd, 0x80247009, bytes(36)))
        print(repr(t), calendar.timegm((b[5] + 1900, b[4] + 1, b[3], b[2], b[1], b[0], 0, 0, 0)))
    except OSError as e:
        print("ERR", e)
    finally:
        os.close(fd)
"""

def t_ntp_clock(o):
    """On each radio: /var/log/ntpdate.log says the last start's NTP set the clock (ntpdate's 'adjust/step time
    server' line) and the clock chip from it ('Clock chip: set from the network's clock'); the system clock within
    1 s of this computer's (the SSH round trip's half allowed), the clock chip (/dev/rtc1) within 2 s of it. The
    start itself (x6x00-reboot) is never made here: the bench never restarts a radio; the last start's log is read"""
    H.owner_gate("internet", "the radios' clock set from NTP servers on the internet")
    res = {}
    try:
        for n, r in _both(o):
            out = res[n] = {}
            with o.step(f"{n}: ntpdate.log, the system clock against this computer's, the clock chip") as s:
                log = oa.ssh(r, "tail -60 /var/log/ntpdate.log 2>/dev/null; true")
                ok_line = [x for x in log.splitlines() if re.search(r"ntpdate\[\d+\]: (adjust|step) time server", x)]
                chip = [x for x in log.splitlines() if "Clock chip: set from the network" in x]
                t0 = time.time()
                got = bench.ssh(r.host, "python3 -", timeout=40, input=RTC_READ_PY).split()
                t1 = time.time()
                if len(got) < 2 or got[0] == "ERR":
                    raise Refused(f"{n}: the clocks not read ({' '.join(got)[:120]})")
                sys_t, rtc_t = float(got[0]), int(got[1])
                off, rtt = sys_t - (t0 + t1) / 2, t1 - t0
                out.update(ntp_lines=len(ok_line), chip_lines=len(chip), offset_s=round(off, 2), rtt_s=round(rtt, 2),
                           rtc_s=round(rtc_t - sys_t, 1))
                if not ok_line:
                    raise Refused(f"{n}: no 'adjust/step time server' line in /var/log/ntpdate.log "
                                  f"({_short(log[-200:], 200)!r})")
                if abs(off) > 1.0 + rtt / 2:
                    raise Refused(f"{n}: its clock {off:+.2f} s from this computer's (round trip {rtt:.2f} s)")
                if abs(rtc_t - sys_t) > 2.0:
                    raise Refused(f"{n}: the clock chip {rtc_t - sys_t:+.1f} s from the system clock")
                s.confirm(f"NTP set it ({len(ok_line)} lines), {off:+.2f} s, chip {rtc_t - sys_t:+.1f} s")
        return True, f"both clocks from NTP and on the clock chip: {res}", res
    except (Refused, ConnectionError, OSError, subprocess.SubprocessError) as e:
        return False, f"{type(e).__name__}: {e}" if not isinstance(e, Refused) else str(e), res


# ==== S49ntp stop ends ntpd only (net-ntp-stop-only-ntpd) ====

# One SSH call: a stand-in process (sleep) whose pid goes into ntpd's pidfile, as ntpd's own pidfile left behind
# does once its pid is another process's; S49ntp stop with ntpd running (A), then with it stopped (B), the clock set
# to itself between as the bench's NTP tests do; start (C) with the pidfile stale again. Tailscale's supervisor
# (its lock's pid) read before and after
NTP_STOP_SH = r"""
sup() { p=$(cat /run/tailscale/lock 2>/dev/null); [ -n "$p" ] && tr '\0' ' ' < /proc/$p/cmdline 2>/dev/null |
        grep -q 'x6100-tailscale run' && echo $p || echo none; }
echo "OURS $(grep -c 'OpenX6X00' /etc/init.d/S49ntp)"
echo "SUP0 $(sup)"
echo "NTPD0 $(pidof ntpd)"
sleep 600 < /dev/null > /dev/null 2>&1 &
S=$!
echo $S > /var/run/ntpd.pid
/etc/init.d/S49ntp stop > /dev/null 2>&1
sleep 1
echo "A ntpd=$(pidof ntpd) standin=$(kill -0 $S 2> /dev/null && echo alive || echo gone)"
python3 -c 'import time; time.clock_settime(time.CLOCK_REALTIME, time.time())'
echo $S > /var/run/ntpd.pid
/etc/init.d/S49ntp stop > /dev/null 2>&1
sleep 1
echo "B standin=$(kill -0 $S 2> /dev/null && echo alive || echo gone)"
/etc/init.d/S49ntp start > /dev/null 2>&1
sleep 2
echo "C ntpd=$(pidof ntpd) pidfile=$(cat /var/run/ntpd.pid 2> /dev/null) standin=$(kill -0 $S 2> /dev/null && echo alive || echo gone)"
kill $S 2> /dev/null
sleep 3
echo "SUP1 $(sup)"
"""


def t_ntp_stop_only_ntpd(o):
    """On each radio, S49ntp (the image's, ours: buildroot's with stop matching ntpd itself) with ntpd's pidfile naming
    another process (a stand-in sleep), as a pidfile left by an ntpd that ended does once its pid is reused (pids wrap
    at 32768 in hours): stop with ntpd running ends ntpd and leaves the stand-in; stop with ntpd stopped and the clock
    set to itself between (as the NTP tests do) leaves it too; start clears the stale pidfile and starts ntpd (its own
    pid written). Tailscale's supervisor, where one ran, the same process after (buildroot's stop killed it on 12-06
    07:39 and Tailscale stayed off with its switch on). ntpd running at the end"""
    res = {}
    try:
        for n, r in _both(o):
            out = res[n] = {}
            with o.step(f"{n}: S49ntp stop/start with a stale pidfile: only ntpd ended, the stand-in and Tailscale's "
                        f"supervisor kept, ntpd started again") as s:
                got = {}
                for x in bench.ssh(r.host, "sh -s", timeout=60, input=NTP_STOP_SH).splitlines():
                    k, _, v = x.partition(" ")
                    got[k] = v.strip()
                kv = {k: dict(p.split("=", 1) for p in got.get(k, "").split() if "=" in p) for k in ("A", "B", "C")}
                out.update(ours=got.get("OURS") == "1", sup=(got.get("SUP0"), got.get("SUP1")), ntpd0=got.get("NTPD0"),
                           a=kv["A"], b=kv["B"], c=kv["C"])
                bad = []
                if not out["ours"]:
                    bad.append("the image's S49ntp is buildroot's (stop kills the pidfile's pid, whatever it is)")
                if kv["A"].get("standin") != "alive" or kv["A"].get("ntpd"):
                    bad.append(f"stop with ntpd running: {kv['A']} (ntpd ended, the stand-in alive wanted)")
                if kv["B"].get("standin") != "alive":
                    bad.append(f"stop with ntpd stopped: the stand-in {kv['B'].get('standin')}")
                c = kv["C"]
                if not c.get("ntpd") or c.get("pidfile") != c.get("ntpd") or c.get("standin") != "alive":
                    bad.append(f"start: {c} (ntpd running, its own pid in the pidfile, the stand-in alive wanted)")
                if got.get("SUP0") != got.get("SUP1"):
                    bad.append(f"Tailscale's supervisor {got.get('SUP0')} before, {got.get('SUP1')} after")
                if bad:
                    raise Refused(f"{n}: {'; '.join(bad)}")
                s.confirm(f"ntpd {got.get('NTPD0')} -> {c.get('ntpd')}, the stand-in kept, supervisor "
                          f"{got.get('SUP0')} kept")
        return True, f"S49ntp ends ntpd only on both: {res}", res
    except (Refused, ConnectionError, OSError, subprocess.SubprocessError) as e:
        return False, f"{type(e).__name__}: {e}" if not isinstance(e, Refused) else str(e), res
    finally:
        for r in o.r.values():
            try:
                oa.ssh(r, "pidof ntpd > /dev/null || /etc/init.d/S49ntp start > /dev/null 2>&1; true")
            except (Refused, OSError, subprocess.SubprocessError):
                pass


# ==== tailscaled on the radio, read (tailscale-no-logs-priority, tailscale-taildrop-refused in part) ====

TS_READ = r"""
p=$(pidof tailscaled); g=$(pidof x6100_gui); a=$(pidof pulseaudio)
echo "CMD $(tr '\0' ' ' < /proc/$p/cmdline 2>/dev/null)"
for q in $p $g $a; do awk '{printf "%s ", $19}' /proc/$q/stat 2>/dev/null; done | sed 's/^/NICE /'; echo
echo "RSS $(awk '/VmRSS/{print $2}' /proc/$p/status 2>/dev/null)"
echo "RESOLV $(cat /etc/resolv.conf 2>/dev/null | tr '\n' ' ')"
echo "DROP $(mount | grep ' /var/lib/tailscale/files ' | tr '\n' ' ')"
"""


def _ts_running(r):
    st, d = _web(r, "/api/tailscale")
    if st != 200 or not isinstance(d, dict):
        raise Refused(f"{r.name}: GET /api/tailscale {st}")
    if d.get("state") != "running":
        raise Refused(f"{r.name}: Tailscale {d.get('state')!r} ({d.get('text')!r}): the owner turns it on and logs in "
                      f"(Settings > Wireless > TAILSCALE)")
    return d


def _ts_gate(o):
    """Tailscale connected on both radios, or the test NOT RUN before it touches anything: turning it on and logging
    in is the owner's (Settings > Wireless > TAILSCALE). A web server that does not answer is no such state: the test
    goes on and fails on it (2026-11-28: three Tailscale tests FAILED on 'off')"""
    off = []
    for n, r in _both(o):
        st, d = _web(r, "/api/tailscale")
        if st == 200 and isinstance(d, dict) and d.get("state") != "running":
            off.append(f"{n} {d.get('state')!r}")
    if off:
        raise Refused(f"needs the owner's word: Tailscale on and logged in on both radios ({', '.join(off)})")


def t_tailscale_local(o):
    """On each radio with Tailscale connected: tailscaled runs with --no-logs-no-support and in userspace
    (--tun=userspace-networking), at a lower priority than the GUI and PulseAudio (a higher nice), in under 60 MB;
    /etc/resolv.conf names no Tailscale DNS (100.100.100.100); Taildrop's inbox is a 1 MB tmpfs"""
    H.owner_gate("internet", "Tailscale connected on the radios (the owner's tailnet)")
    _ts_gate(o)
    res = {}
    try:
        for n, r in _both(o):
            out = res[n] = {}
            with o.step(f"{n}: tailscaled's command line, priority, memory; resolv.conf; Taildrop's inbox") as s:
                _ts_running(r)
                got = {x.split(" ", 1)[0]: (x.split(" ", 1) + [""])[1] for x in oa.ssh(r, TS_READ).splitlines()
                       if " " in x}
                nice = [int(v) for v in got.get("NICE", "").split() if v.lstrip("-").isdigit()]
                rss = int(got.get("RSS", "0").split()[0] or 0) if got.get("RSS", "").split() else 0
                out.update(cmd="--no-logs-no-support" in got.get("CMD", ""),
                           userspace="--tun=userspace-networking" in got.get("CMD", ""), nice=nice, rss_kb=rss,
                           dns_kept="100.100.100.100" not in got.get("RESOLV", ""),
                           drop=bool(re.search(r"tmpfs .*size=1024k", got.get("DROP", ""))))
                bad = [k for k in ("cmd", "userspace", "dns_kept", "drop") if not out[k]]
                if len(nice) < 3 or not (nice[0] > nice[1] and nice[0] > nice[2]):
                    bad.append(f"nice {nice} (tailscaled, GUI, PulseAudio)")
                if not rss or rss > 60000:
                    bad.append(f"{rss} kB")
                if bad:
                    raise Refused(f"{n}: tailscaled: {bad} ({_short(got, 160)})")
                s.confirm(f"no logs, userspace, nice {nice}, {rss // 1024} MB, DNS untouched, 1 MB inbox")
        return True, f"tailscaled as it should run on both: {res}", res
    except (Refused, ConnectionError, OSError, subprocess.SubprocessError) as e:
        return False, f"{type(e).__name__}: {e}" if not isinstance(e, Refused) else str(e), res


# ==== The X6100's WiFi driver (network-x6100-8723bu-workaround) ====

def t_x6100_wifi_driver(o):
    """The X6100's card image: 8723bu loaded, rtl8xxxu not, /etc/modprobe.d/x6100-wifi.conf blacklisting rtl8xxxu and
    setting 8723bu's options. An access point that never answers 8723bu's association needs the owner's
    (net-8723bu-ap)"""
    r = o.r[H.A]
    res = {}
    try:
        with o.step("x6100: lsmod and modprobe.d") as s:
            mods = oa.ssh(r, "lsmod | grep -E '8723bu|rtl8xxxu'; true")
            conf = oa.ssh(r, "cat /etc/modprobe.d/x6100-wifi.conf 2>/dev/null; true")
            res.update(loaded=sorted(set(re.findall(r"^(8723bu|rtl8xxxu)\b", mods, re.M))),
                       blacklisted="blacklist rtl8xxxu" in conf, options="options 8723bu" in conf)
            if res["loaded"] != ["8723bu"] or not res["blacklisted"] or not res["options"]:
                raise Refused(f"x6100: WiFi driver {res} ({_short(conf, 120)!r})")
            s.confirm(f"{res}")
        return True, f"the X6100's WiFi on 8723bu with its workaround's settings: {res}", res
    except (Refused, ConnectionError, OSError, subprocess.SubprocessError) as e:
        return False, f"{type(e).__name__}: {e}" if not isinstance(e, Refused) else str(e), res


def t_8723bu_ap(o):
    """The owner joins the X6100 to an access point that never answered 8723bu's association (MediaTek GL-MT3000 /
    MT3600BE, UniFi U6+) from its WiFi window, then back to the usual network: dmesg has 'auth success, start assoc'
    followed by an association, with 8723bu the driver"""
    H.owner_gate("hands", "the owner joins the X6100 to a MediaTek or UniFi access point and back")
    r = o.r[H.A]
    res = {}
    try:
        lines0 = int(oa.ssh(r, "dmesg | wc -l").strip() or 0)
        with _hands(o), _silent(o, [H.A], "the owner joins another access point"):
            with o.step("x6100: the owner joins it to the MediaTek/UniFi access point (and back)") as s:
                _banner(o, "OWNER: X6100 APP>WiFi: join the MediaTek/UniFi AP, then the usual one again")
                _gone(o, H.A, 900)
                _back(o, H.A, "back on the usual network", 1800)
                s.confirm("left and back")
        with o.step("x6100: dmesg: auth success, start assoc, then associated; 8723bu") as s:
            d = oa.ssh(r, "dmesg", 30).splitlines()[max(0, lines0 - 50):]
            i = next((k for k, x in enumerate(d) if "auth success, start assoc" in x), None)
            assoc = i is not None and any(re.search(r"(?i)assoc(iate)?d?\b.*(success|ok)|associated", x)
                                          for x in d[i + 1:])
            mods = oa.ssh(r, "lsmod | grep -E '^(8723bu|rtl8xxxu)'; true")
            res.update(auth_line=i is not None, associated=assoc, driver=mods.split()[0] if mods.split() else None)
            if not assoc or res["driver"] != "8723bu":
                raise Refused(f"x6100: {res}")
            s.confirm(f"{res}")
        return True, f"8723bu associated with the access point: {res}", res
    except (Refused, ConnectionError, OSError, subprocess.SubprocessError) as e:
        return False, f"{type(e).__name__}: {e}" if not isinstance(e, Refused) else str(e), res
    finally:
        oa.home_both(o)


# ==== Tailscale from this computer (tailscale-reach-services, tailscale-localhost-exposure, -taildrop-refused) ====

def _rig(host, port=4532, secs=4.0):
    """A rigctld's answer to \\get_info"""
    s = socket.create_connection((host, port), 6)
    try:
        s.sendall(b"\\get_info\n")
        s.settimeout(secs)
        got = b""
        while True:
            try:
                d = s.recv(4096)
            except socket.timeout:
                break
            if not d:
                break
            got += d
            if b"\n" in got:
                break
        return got.decode(errors="replace").strip()
    finally:
        s.close()


def t_ts_reach(o):
    """From this computer over the tailnet, to each radio's Tailscale address: /panel 200, TCI on 50001 greets, the
    remote on 50002 unpaired is view only ('set vol 1' -> 'err view only', the volume unchanged); the radio's
    localhost services handed over by userspace Tailscale: gpsd on 2947 answers ?VERSION; 4532 is Pat's rigctld (its
    \\get_info as on the radio itself, not the GUI's the LAN gets)"""
    H.owner_gate("internet", "Tailscale connected on the radios and on this computer")
    _ts_gate(o)
    from suite_cover import LOCAL_RIG
    res = {}
    try:
        for n, r in _both(o):
            out = res[n] = {}
            with o.step(f"{n}: its tailnet address reached from this computer; /panel 200") as s:
                d = _ts_running(r)
                ts = d.get("ip")
                if not ts:
                    raise Refused(f"{n}: Tailscale gives no address")
                try:
                    socket.create_connection((ts, 80), 6).close()
                except OSError as e:
                    raise Refused(f"{n}: this computer does not reach the radio's tailnet address ({e}): is it on the "
                                  f"tailnet?")
                req = urllib.request.Request(f"http://{ts}/panel", headers={"Host": ts})
                with urllib.request.urlopen(req, timeout=15) as resp:
                    out["panel"] = resp.status
                if out["panel"] != 200:
                    raise Refused(f"{n}: /panel over the tailnet {out['panel']}")
                s.confirm("/panel 200")
            with o.step(f"{n}: TCI greets on 50001; the remote unpaired is view only on 50002") as s:
                t = _raw(ts, port=50001)
                greet = _texts(t, 3.0)
                t.close()
                vol0 = r.state.get("vol")
                c = _raw(ts, screen_off=False)
                _texts(c, 1.0)
                c.send("set vol 1")
                err = _until(c, lambda x: x.startswith("err "), 4)
                c.close()
                time.sleep(0.5)
                out.update(tci=any(x.startswith(("protocol:", "ready")) for x in greet), view=err,
                           vol=(vol0, r.state.get("vol")))
                if not out["tci"]:
                    raise Refused(f"{n}: TCI over the tailnet greeted {greet[:3]}")
                if not err or "view only" not in err or r.state.get("vol") != vol0:
                    raise Refused(f"{n}: an unpaired 'set vol 1' over the tailnet: {err!r}, volume {out['vol']}")
                s.confirm(f"TCI greeted, {err!r}")
            with o.step(f"{n}: gpsd on 2947 and Pat's rigctld on 4532 through userspace Tailscale") as s:
                try:
                    g = socket.create_connection((ts, 2947), 6)
                    g.sendall(b"?VERSION;\n")
                    g.settimeout(4)
                    gv = g.recv(4096).decode(errors="replace")
                    g.close()
                except OSError as e:
                    gv = f"no answer: {e}"
                net, local, lan = _rig(ts), oa.ssh(r, LOCAL_RIG).strip(), _rig(_ip(r))
                out.update(gpsd='"class":"VERSION"' in gv, pat=bool(net) and net == local, lan_differs=lan != net)
                if not out["gpsd"]:
                    raise Refused(f"{n}: gpsd on 2947 over the tailnet: {gv[:80]!r}")
                if not out["pat"] or not out["lan_differs"]:
                    raise Refused(f"{n}: 4532 over the tailnet {net[:60]!r}, Pat's on the radio {local[:60]!r}, the "
                                  f"LAN's {lan[:60]!r}")
                s.confirm("gpsd's version, Pat's rigctld")
        return True, f"the radios' services over the tailnet: {res}", res
    except (Refused, OSError, urllib.error.URLError) as e:
        return False, str(e), res


def _ts_cli():
    for p in (shutil.which("tailscale"), "/Applications/Tailscale.app/Contents/MacOS/Tailscale"):
        if p and os.path.exists(p):
            return p
    return None


def t_ts_taildrop(o):
    """A 2 MB file sent to each radio with Taildrop from this computer (tailscale file cp) fails: its inbox is 1 MB of
    memory; nothing of it on the root filesystem (its free space within 512 kB), nothing over 1 MB in the inbox; what
    is left of it there removed"""
    H.owner_gate("internet", "Taildrop from this computer to the radios over the owner's tailnet")
    cli = _ts_cli()
    if not cli:                         # the owner's to install and log in (2026-11-28: it FAILED on this)
        raise Refused("needs the owner's word: a Tailscale CLI on this computer, logged in to the radios' tailnet "
                      "(tailscale on the PATH or /Applications/Tailscale.app)")
    _ts_gate(o)
    res = {}
    tmpd = tempfile.mkdtemp(prefix="bench_taildrop_")
    path = os.path.join(tmpd, "bench_taildrop_2mb.bin")
    with open(path, "wb") as f:
        f.write(os.urandom(2 << 20))
    try:
        for n, r in _both(o):
            out = res[n] = {}
            with o.step(f"{n}: 2 MB by Taildrop refused; the root filesystem untouched") as s:
                d = _ts_running(r)
                free0 = int(oa.ssh(r, "df -k / | tail -1").split()[3])
                p = subprocess.run([cli, "file", "cp", path, f"{d.get('ip')}:"], capture_output=True, text=True,
                                   timeout=120)
                time.sleep(2)
                free1 = int(oa.ssh(r, "df -k / | tail -1").split()[3])
                big = oa.ssh(r, "find /var/lib/tailscale/files -type f -size +1000k 2>/dev/null; true").split()
                oa.ssh(r, "find /var/lib/tailscale/files -name 'bench_taildrop*' -exec rm -f {} + 2>/dev/null; true")
                out.update(rc=p.returncode, said=(p.stderr or p.stdout).strip()[-120:], free_kb=free0 - free1,
                           big=len(big))
                if p.returncode == 0 or big:
                    raise Refused(f"{n}: Taildrop of 2 MB: exit {p.returncode}, {len(big)} files over 1 MB in the "
                                  f"inbox")
                if abs(free0 - free1) > 512:
                    raise Refused(f"{n}: the root filesystem's free space moved {free0 - free1} kB")
                s.confirm(f"refused ({out['said'][:60]!r})")
        return True, f"Taildrop refused on both: {res}", res
    except (Refused, OSError, subprocess.SubprocessError) as e:
        return False, str(e), res
    finally:
        shutil.rmtree(tmpd, ignore_errors=True)


# ==== Tailscale Off/On, Log out (tailscale-logout-off) ====

def _ts_state(r):
    st, d = _web(r, "/api/tailscale")
    return d if isinstance(d, dict) else {}


def _ts_off_on(o, n, out):
    """Off: tailscaled stops (no process), the login kept: On: Connected again without a new login"""
    r = o.r[n]
    with o.step(f"{n}: Tailscale Off: tailscaled stops") as s:
        st, ans = _web(r, "/api/tailscale", "POST", {"action": "off"}, timeout=40)
        if st != 200:
            raise Refused(f"{n}: Off: {st} {_msg(ans)}")
        _until_true(f"{n}: Tailscale off", lambda: _ts_state(r).get("state") == "off", 40, 1.0)
        pid = oa.ssh(r, "pidof tailscaled; true").strip()
        if pid:
            raise Refused(f"{n}: tailscaled still running after Off ({pid})")
        s.confirm("off, no tailscaled")
    with o.step(f"{n}: Tailscale On: Connected again, no login asked") as s:
        st, ans = _web(r, "/api/tailscale", "POST", {"action": "on"}, timeout=40)
        if st != 200:
            raise Refused(f"{n}: On: {st} {_msg(ans)}")
        seen = set()

        def up():
            x = _ts_state(r).get("state")
            seen.add(x)
            if x == "login":
                raise SystemExit
            return x == "running"
        try:
            _until_true(f"{n}: Tailscale connected again", up, 120, 1.0)
        except SystemExit:
            raise Refused(f"{n}: On after Off asked for a new login (the login not kept)")
        out["states_on"] = sorted(x for x in seen if x)
        s.confirm(f"connected ({out['states_on']})")


def t_ts_off_on(o):
    """On each radio with Tailscale connected: Off (POST /api/tailscale off) stops tailscaled and keeps the login, On
    connects again without asking for one"""
    H.owner_gate("internet", "Tailscale turned off and on again on the radios (the owner's tailnet)")
    _ts_gate(o)
    res = {}
    try:
        for n, r in _both(o):
            res[n] = {}
            _ts_running(r)
            _ts_off_on(o, n, res[n])
        return True, f"Tailscale Off kept the login, On connected again: {res}", res
    except (Refused, ConnectionError, OSError, subprocess.SubprocessError) as e:
        return False, f"{type(e).__name__}: {e}" if not isinstance(e, Refused) else str(e), res
    finally:
        for r in o.r.values():          # Tailscale left on, as it was found
            if _ts_state(r).get("state") == "off":
                _web(r, "/api/tailscale", "POST", {"action": "on"}, timeout=40)


def t_ts_logout(o):
    """On each radio with Tailscale connected, the owner at it: Off and On keep the login; Log out from the web page
    (POST logout) forgets it: 'Waiting for your login' at once; the owner logs in again; on the radio, Settings >
    Wireless > TAILSCALE's Log out pressed once does nothing yet (still connected 30 s on), pressed again it logs out;
    the owner logs in again"""
    H.owner_gate("internet", "Tailscale logged out on the radios")
    H.owner_gate("hands", "the owner logs each radio in to Tailscale again, twice, and presses Log out on the radio")
    _ts_gate(o)
    res = {}
    try:
        for n, r in _both(o):
            out = res[n] = {}
            _ts_running(r)
            _ts_off_on(o, n, out)
            with o.step(f"{n}: Log out from the web page: 'Waiting for your login'") as s:
                st, ans = _web(r, "/api/tailscale", "POST", {"action": "logout"}, timeout=40)
                if st != 200:
                    raise Refused(f"{n}: Log out: {st} {_msg(ans)}")
                d = _until_true(f"{n}: the login asked", lambda: (lambda x: x if x.get("state") == "login" else None)(
                    _ts_state(r)), 40, 1.0)
                out["logout_text"] = d.get("text")
                if "Waiting for your login" not in str(d.get("text")):
                    raise Refused(f"{n}: after Log out it says {d.get('text')!r}")
                s.confirm(d.get("text"))
            with _hands(o):
                with o.step(f"{n}: the owner logs in again") as s:
                    _owner_wait(o, f"OWNER: {n.upper()} Tailscale asks a login: log in (web Tailscale page's link)",
                                lambda: _ts_state(r).get("state") == "running", 900, [r])
                    s.confirm("connected")
                with o.step(f"{n}: Log out on the radio pressed once: still connected 30 s on") as s:
                    _banner(o, f"OWNER: {n.upper()} Settings>Wireless>TAILSCALE: press Log out ONCE, then wait", [r])
                    time.sleep(45)
                    if _ts_state(r).get("state") != "running":
                        raise Refused(f"{n}: one press of the radio's Log out logged out")
                    s.confirm("still connected")
                with o.step(f"{n}: pressed twice: logged out; the owner logs in again") as s:
                    _owner_wait(o, f"OWNER: {n.upper()} Settings>Wireless>TAILSCALE: press Log out TWICE",
                                lambda: _ts_state(r).get("state") == "login", 300, [r])
                    _owner_wait(o, f"OWNER: {n.upper()} logged out: log in to Tailscale again",
                                lambda: _ts_state(r).get("state") == "running", 900, [r])
                    s.confirm("two presses logged out; connected again")
        return True, f"Tailscale Off/On kept the login, Log out forgot it (two presses on the radio): {res}", res
    except (Refused, ConnectionError, OSError, subprocess.SubprocessError) as e:
        return False, f"{type(e).__name__}: {e}" if not isinstance(e, Refused) else str(e), res
    finally:
        oa.home_both(o)


# ==== Tailscale Funnel (funnel-enable, funnel-pages-only, funnel-owns-funnel, funnel-persist) ====

# The radio's serve config through tailscaled's local API (no tailscale CLI on the radio): what is funnelled and
# served, a funnel made by hand on 8443 added or taken away
SERVE_PY = r"""
import http.client, json, socket, sys
class C(http.client.HTTPConnection):
    def connect(self):
        self.sock = socket.socket(socket.AF_UNIX)
        self.sock.settimeout(10)
        self.sock.connect('/run/tailscale/tailscaled.sock')
def api(m, p, body=None, hdr=None):
    c = C('local-tailscaled.sock', timeout=10)
    h = {'Sec-Tailscale': 'localapi'}
    h.update(hdr or {})
    d = None
    if body is not None:
        d = json.dumps(body)
        h['Content-Type'] = 'application/json'
    c.request(m, '/localapi/v0/' + p, body=d, headers=h)
    r = c.getresponse()
    return r.status, {k.lower(): v for k, v in r.getheaders()}, r.read()
what, name = sys.argv[1], sys.argv[2]
st, hdr, b = api('GET', 'serve-config')
cur = json.loads(b or b'{}') or {}
hp = name + ':8443'
if what == 'show':
    print(json.dumps({'funnel': sorted(k for k, v in (cur.get('AllowFunnel') or {}).items() if v),
                      'tcp': sorted((cur.get('TCP') or {}).keys()), 'web': sorted((cur.get('Web') or {}).keys())}))
else:
    if what == 'add':
        cur.setdefault('TCP', {})['8443'] = {'HTTPS': True}
        cur.setdefault('Web', {})[hp] = {'Handlers': {'/': {'Proxy': 'http://127.0.0.1:80'}}}
        cur.setdefault('AllowFunnel', {})[hp] = True
    else:
        (cur.get('TCP') or {}).pop('8443', None)
        (cur.get('Web') or {}).pop(hp, None)
        (cur.get('AllowFunnel') or {}).pop(hp, None)
    st, _, b = api('POST', 'serve-config', cur, {'If-Match': hdr.get('etag', '')})
    print(what, st)
"""


# The funnels tailscaled's state file keeps for its next start (its _serve keys, base64 JSON): their count
STATE_FUNNELS = ("python3 -c \"import base64,json\n"
                 "try:\n d=json.load(open('/var/lib/tailscale/tailscaled.state'))\nexcept Exception:\n d={}\n"
                 "n=0\nfor k,v in d.items():\n if k.startswith('_serve'):\n"
                 "  try:\n   j=json.loads(base64.b64decode(v) or b'{}')\n  except Exception:\n   j={}\n"
                 "  n+=sum(1 for x in (j.get('AllowFunnel') or {}).values() if x)\nprint(n)\"")


def _serve(r, what, name):
    b64 = base64.b64encode(SERVE_PY.encode()).decode()
    out = oa.ssh(r, f"python3 -c \"import base64,sys;sys.argv=['s','{what}','{name}'];"
                    f"exec(base64.b64decode('{b64}'))\"", 30).strip()
    if what == "show":
        return json.loads(out.splitlines()[-1])
    return out


def _curl_public(host, path, follow=False):
    """(status, final URL, body) of https://host/path from the internet: the name looked up in public DNS, not the
    tailnet's MagicDNS (this computer may be on the tailnet)"""
    ips = subprocess.run(["dig", "+short", "@one.one.one.one", host, "A"], capture_output=True, text=True,
                         timeout=20).stdout.split()
    ips = [x for x in ips if re.fullmatch(r"\d+\.\d+\.\d+\.\d+", x)]
    if not ips:
        return None, "", ""
    out = tempfile.NamedTemporaryFile(delete=False)
    out.close()
    try:
        p = subprocess.run(["curl", "-s", "-m", "25", "--resolve", f"{host}:443:{ips[0]}", "-o", out.name, "-w",
                            "%{http_code} %{url_effective}"] + (["-L"] if follow else []) + [f"https://{host}{path}"],
                           capture_output=True, text=True, timeout=40)
        code, _, final = p.stdout.partition(" ")
        return int(code or 0), final, open(out.name, errors="replace").read()
    finally:
        os.remove(out.name)


def t_ts_funnel(o):
    """On each radio with Tailscale connected, the owner's word for the Panel on the internet: Funnel on (POST
    funnel_on): status funnel on, Public https://<name>/panel, /mnt/tailscale.conf funnel=1. From the internet (the
    name in public DNS): /panel 200 without the configurator's menu and without the callsign, /remote 200, /settings
    leading to the Panel. A funnel made by hand on 8443 (tailscaled's local API) is taken off the internet within 75 s,
    its serving to the tailnet left. The web server restarted: Funnel on again. Tailscale Off: no funnel in tailscaled
    (its process gone); On: Funnel back. Funnel as found after"""
    H.owner_gate("internet", "Tailscale connected on the radios")
    H.owner_gate("hands", "Funnel puts each radio's Panel and Screen page on the internet (behind its key) for minutes")
    _ts_gate(o)
    res = {}
    try:
        for n, r in _both(o):
            out = res[n] = {}
            d0 = _ts_running(r)
            name = d0.get("name", "")
            was = bool(d0.get("funnel_wanted"))
            call = str(oa.cfg(r, "callsign") or "").upper()
            try:
                with o.step(f"{n}: Funnel on: Public https://<name>/panel, funnel=1 kept") as s:
                    st, ans = _web(r, "/api/tailscale", "POST", {"action": "funnel_on"}, timeout=40)
                    if st != 200:
                        raise Refused(f"{n}: funnel_on: {st} {_msg(ans)}")

                    def on():
                        x = _ts_state(r)
                        if x.get("funnel") == "enable":
                            raise Refused(f"{n}: the tailnet must allow Funnel first (the web Tailscale page's link)")
                        return x if x.get("funnel") == "on" and x.get("public") else None
                    d = _until_true(f"{n}: Funnel on", on, 180, 2.0)
                    pub = urllib.parse.urlsplit(d["public"]).hostname or ""
                    conf = oa.ssh(r, "cat /mnt/tailscale.conf 2>/dev/null; true")
                    out.update(public_path=urllib.parse.urlsplit(d["public"]).path, conf="funnel=1" in conf)
                    if out["public_path"] != "/panel" or not pub.endswith(".ts.net") or not out["conf"]:
                        raise Refused(f"{n}: Funnel on: public {out['public_path']!r} on a .ts.net name "
                                      f"{pub.endswith('.ts.net')}, funnel=1 {out['conf']}")
                    s.confirm("on, /panel public, funnel=1")
                with o.step(f"{n}: from the internet: /panel without menu or callsign, /remote, /settings to the "
                            f"Panel") \
                        as s:
                    code = 0
                    end = time.time() + 600            # a new name can take minutes to be found everywhere
                    while time.time() < end:
                        code, final, body = _curl_public(pub, "/panel")
                        if code == 200:
                            break
                        time.sleep(20)
                    if code != 200:
                        raise Refused(f"{n}: https://<name>/panel from the internet: {code}")
                    menu = bool(re.search(r'href="/(network|settings|backup|files)', body))
                    has_call = bool(call) and call.lower() in body.lower()
                    rcode, _, _ = _curl_public(pub, "/remote")
                    scode, sfinal, sbody = _curl_public(pub, "/settings", follow=True)
                    out.update(menu=menu, callsign=has_call, remote=rcode, settings=(scode, sfinal.endswith("/panel")
                                                                                    or sbody[:2000] == body[:2000]))
                    if menu or has_call or rcode != 200 or scode != 200 or not out["settings"][1]:
                        raise Refused(f"{n}: Funnel's pages: menu {menu}, callsign in it {has_call}, /remote {rcode}, "
                                      f"/settings {out['settings']}")
                    s.confirm("the Panel alone, no callsign; /remote; /settings to the Panel")
                with o.step(f"{n}: a funnel made by hand on 8443: off the internet within 75 s, still served") as s:
                    _serve(r, "add", name)
                    try:
                        t0 = time.time()
                        cur = _serve(r, "show", name)
                        if f"{name}:8443" not in cur["funnel"]:
                            raise Refused(f"{n}: the hand-made funnel did not take ({cur})")
                        while time.time() - t0 < 75:
                            time.sleep(5)
                            cur = _serve(r, "show", name)
                            if f"{name}:8443" not in cur["funnel"]:
                                break
                        out.update(hand_off_s=round(time.time() - t0), after=cur)
                        if f"{name}:8443" in cur["funnel"]:
                            raise Refused(f"{n}: the hand-made funnel still on the internet after 75 s")
                        if f"{name}:443" not in cur["funnel"]:
                            raise Refused(f"{n}: the radio's own funnel went with the hand-made one ({cur})")
                        if "8443" not in cur["tcp"]:
                            raise Refused(f"{n}: the hand-made serving to the tailnet went too ({cur})")
                        s.confirm(f"taken off in {out['hand_off_s']} s; served to the tailnet still")
                    finally:
                        _serve(r, "del", name)
                with o.step(f"{n}: the web server restarted: Funnel on again") as s:
                    oa.ssh(r, "/etc/init.d/S96webserver restart >/dev/null 2>&1; true", 60)
                    _until_true(f"{n}: the web server back", lambda: _web(r, "/api/tailscale")[0] == 200, 60, 2.0)
                    _until_true(f"{n}: Funnel on after the restart", lambda: _ts_state(r).get("funnel") == "on" and
                                f"{name}:443" in _serve(r, "show", name)["funnel"], 60, 2.0)
                    s.confirm("on again")
                with o.step(f"{n}: Tailscale Off: no funnel left (tailscaled gone); On: Funnel back") as s:
                    _web(r, "/api/tailscale", "POST", {"action": "off"}, timeout=40)
                    _until_true(f"{n}: off", lambda: _ts_state(r).get("state") == "off", 40, 1.0)
                    left = oa.ssh(r, "pidof tailscaled; true").split() + oa.ssh(r, STATE_FUNNELS).split()
                    _web(r, "/api/tailscale", "POST", {"action": "on"}, timeout=40)
                    t0 = time.time()
                    _until_true(f"{n}: Funnel back after On", lambda: _ts_state(r).get("funnel") == "on", 120, 2.0)
                    out.update(off_left=left, back_s=round(time.time() - t0))
                    if left != ["0"]:
                        raise Refused(f"{n}: after Off: {left} (tailscaled's pid, then the funnels in its state)")
                    s.confirm(f"none while off; back {out['back_s']} s after On")
            finally:
                if not was:
                    _web(r, "/api/tailscale", "POST", {"action": "funnel_off"}, timeout=40)
                    try:
                        _until_true(f"{n}: Funnel off as found", lambda: _ts_state(r).get("funnel") == "off", 60, 2.0)
                    except Refused as e:
                        o.st.ev(str(e), "bad")
        return True, f"Funnel on both: {res}", res
    except (Refused, OSError, subprocess.SubprocessError, ValueError) as e:
        return False, str(e), res
    finally:
        oa.home_both(o)


# ==== The step back to v0.3.6 with Funnel (system-update-funnel-off-downgrade) ====

def t_ts_rollback(o):
    """Only on a radio whose previous version is v0.3.6 (/var/lib/x6100-update/journal.json), with the owner's word for
    a real step back (owner_ok_rollback_036) and the owner there to update it again: Funnel on; tailscaled stopped
    (SIGSTOP) the rollback is refused ('Funnel could not be made sure to be off'), the version unchanged; tailscaled
    going on, the rollback: Funnel taken out of tailscaled before the version changes, 'ok back to 0.3.6; Funnel is off
    now'"""
    H.owner_gate("internet", "Tailscale connected with Funnel")
    H.owner_gate("hands", "a radio goes back to v0.3.6 for real; the owner updates it again after")
    if not os.path.exists(os.path.join(bench.STATE, "owner_ok_rollback_036")):
        raise Refused("needs the owner's word: a real step back to v0.3.6 (owner_ok_rollback_036 not there)")
    res = {}
    try:
        cand = []
        for n, r in _both(o):
            j = oa.ssh(r, "cat /var/lib/x6100-update/journal.json 2>/dev/null; true")
            try:
                jd = json.loads(j) if j.strip() else {}
            except ValueError:
                jd = {}
            res[n] = {"from": jd.get("from"), "state": jd.get("state")}
            if str(jd.get("from", "")).startswith("0.3.6") and jd.get("state") != "rolled back":
                cand.append(n)
        if not cand:
            raise Refused(f"no radio has v0.3.6 as its previous version: {res}")
        for n in cand:
            r, out = o.r[n], res[n]
            name = _ts_running(r).get("name", "")
            v0 = _upd(r).get("running")
            with o.step(f"{n}: Funnel on") as s:
                _web(r, "/api/tailscale", "POST", {"action": "funnel_on"}, timeout=40)
                _until_true(f"{n}: Funnel on", lambda: _ts_state(r).get("funnel") == "on", 180, 2.0)
                s.confirm("on")
            with o.step(f"{n}: tailscaled stopped: the step back refused, the version unchanged") as s:
                oa.ssh(r, "kill -STOP $(pidof tailscaled)")
                try:
                    st, ans = _web(r, "/api/update/rollback", "POST", {}, timeout=30)
                    job = _until_true(f"{n}: the refusal", lambda: (lambda j: j if j and not j.get("running") and
                                                                    j.get("result") else None)(
                        _upd(r).get("job")), 120, 2.0)
                finally:
                    oa.ssh(r, "kill -CONT $(pidof tailscaled); true")
                v1 = _upd(r).get("running")
                out.update(refused=job.get("result", "")[:120], version_kept=v1 == v0)
                if "Funnel could not be made sure to be off" not in job.get("result", "") or v1 != v0:
                    raise Refused(f"{n}: with tailscaled stopped: {job.get('result')!r}, version {v0} -> {v1}")
                s.confirm(out["refused"])
            with o.step(f"{n}: the step back: Funnel out of tailscaled before the version changes") as s:
                _until_true(f"{n}: Funnel on again", lambda: _ts_state(r).get("funnel") == "on", 120, 2.0)
                _web(r, "/api/update/rollback", "POST", {}, timeout=30)
                funnel_gone_first, changed = None, False
                end = time.time() + 300
                while time.time() < end:
                    try:
                        f = _serve(r, "show", name)["funnel"]
                    except (Refused, ValueError, IndexError):
                        f = None
                    d = _upd(r)
                    ver = d.get("running")
                    if f == [] and funnel_gone_first is None:
                        funnel_gone_first = not changed
                    if ver and ver != v0:
                        changed = True
                    job = d.get("job")
                    if job and not job.get("running") and job.get("result"):
                        out["result"] = job["result"][:120]
                        break
                    time.sleep(1.0)
                out["funnel_gone_first"] = funnel_gone_first
                _banner(o, f"OWNER: {n.upper()} went back to v0.3.6: update it again (web Update page)", [r])
                if not str(out.get("result", "")).startswith("ok back to 0.3.6") or "Funnel is off" not in \
                        out.get("result", "") or not funnel_gone_first:
                    raise Refused(f"{n}: the step back: {out.get('result')!r}, Funnel gone first {funnel_gone_first}")
                s.confirm(out["result"])
        return True, f"the step back to v0.3.6 took Funnel off first, refused when it could not: {res}", res
    except (Refused, ConnectionError, OSError, subprocess.SubprocessError) as e:
        return False, f"{type(e).__name__}: {e}" if not isinstance(e, Refused) else str(e), res


# ==== WiFi with the owner at the radios (network-wifi-auto-retry, settings-wireless-wifi-power, -wifi-join,
#      ethernet-no-gateway, usb-tethering) ====

def t_wifi_retry(o):
    """The owner turns the access point off for three minutes and on again: both radios lose their link, retry the
    best saved network by themselves (the GUI log's 'WiFi join failed' and 'WiFi: ... again' lines 15 s, 30 s, 1 min,
    2 min apart, each within 40%) and rejoin untouched. The chip's power-cycle after six failures (20 minutes off) is
    not waited for"""
    H.owner_gate("hands", "the owner turns the WiFi access point off for three minutes and on again")
    res = {}
    try:
        marks = {n: _log_mark(r) for n, r in _both(o)}
        with _hands(o), _silent(o, list(o.r), "the access point off (the owner)"):
            with o.step("the owner turns the access point off: both radios' links go") as s:
                _banner(o, "OWNER: turn the WiFi access point OFF for 3 minutes, then ON again")
                for n in o.r:
                    _gone(o, n, 600)
                s.confirm("both links gone")
            with o.step("the access point on again: both radios back by themselves") as s:
                for n in o.r:
                    _back(o, n, "the access point on again", 1500)
                s.confirm("both back")
        for n, r in _both(o):
            out = res[n] = {}
            with o.step(f"{n}: the GUI log's retries: 15 s, 30 s, 1 min, 2 min apart") as s:
                log = _log_since(r, marks[n])
                tries = [float(m.group(1)) for x in log.splitlines()
                         if re.search(r"WiFi: (the saved networks tried again|joining .* again)", x)
                         for m in [LOGT.search(x)] if m]
                fails = [x for x in log.splitlines() if "WiFi join failed" in x]
                gaps = [round(b - a, 1) for a, b in zip(tries, tries[1:])]
                f0 = next((float(m.group(1)) for x in fails for m in [LOGT.search(x)] if m), None)
                first = round(tries[0] - f0, 1) if tries and f0 is not None and tries[0] > f0 else None
                out.update(tries=len(tries), fails=len(fails), first_s=first, gaps=gaps[:6])
                want = [30, 60, 120, 300]
                if len(tries) < 2:
                    raise Refused(f"{n}: {len(tries)} retries in the GUI log (failed joins {len(fails)})")
                if first is not None and abs(first - 15) > 8:
                    raise Refused(f"{n}: the first retry {first} s after the first failed join, wanted 15")
                bad = [(g, w) for g, w in zip(gaps, want) if abs(g - w) > 0.4 * w]
                if bad:
                    raise Refused(f"{n}: the retries' gaps {gaps[:5]} s, wanted 30, 60, 120, 300 after the first")
                s.confirm(f"{len(tries)} retries, gaps {gaps[:4]} s")
        return True, f"both rejoined by themselves on the retry schedule: {res}", res
    except (Refused, ConnectionError, OSError, subprocess.SubprocessError) as e:
        return False, f"{type(e).__name__}: {e}" if not isinstance(e, Refused) else str(e), res
    finally:
        oa.home_both(o)


def t_wifi_power(o):
    """On each radio in turn the owner switches WiFi off in Settings > Wireless and on again: the link goes and
    comes back; the GUI log says WiFi and Bluetooth powered off and on together (one chip: 'Power off wifi/bt',
    'Power on wifi/bt'); after it nmcli says WiFi enabled and bluetoothctl Powered: yes"""
    H.owner_gate("hands", "the owner switches each radio's WiFi off and on in Settings > Wireless")
    res = {}
    try:
        for n, r in _both(o):
            out = res[n] = {}
            mark = _log_mark(r)
            with _hands(o), _silent(o, [n], "WiFi off and on by the owner"):
                with o.step(f"{n}: the owner: Settings > Wireless, WiFi off, 10 s, on") as s:
                    _banner(o, f"OWNER: {n.upper()} Settings>Wireless: WiFi OFF, wait 10 s, WiFi ON", [r])
                    _gone(o, n, 600)
                    _back(o, n, "WiFi on again", 900)
                    s.confirm("gone and back")
            with o.step(f"{n}: WiFi and Bluetooth off and on together; enabled and powered now") as s:
                log = _log_since(r, mark)
                wifi = oa.ssh(r, "nmcli radio wifi 2>/dev/null; true").strip()
                bt = oa.ssh(r, "bluetoothctl show 2>/dev/null | grep -i powered; true").strip()
                off_i = log.find("Power off wifi/bt")
                on_i = log.find("Power on wifi/bt", off_i + 1) if off_i >= 0 else -1
                out.update(off=off_i >= 0, on=on_i >= 0, nmcli=wifi, bt=bt)
                if off_i < 0 or on_i < 0:
                    raise Refused(f"{n}: the GUI log's power lines: off {off_i >= 0}, on after it {on_i >= 0}")
                if wifi != "enabled" or "yes" not in bt.lower():
                    raise Refused(f"{n}: after: nmcli {wifi!r}, bluetoothctl {bt!r}")
                s.confirm(f"off and on together; {wifi}, {bt}")
        return True, f"WiFi and Bluetooth one switch on both: {res}", res
    except (Refused, ConnectionError, OSError, subprocess.SubprocessError) as e:
        return False, f"{type(e).__name__}: {e}" if not isinstance(e, Refused) else str(e), res
    finally:
        oa.home_both(o)


WRONG_PW = "Q9TSTWRONG"


def t_wifi_join(o):
    """On each radio in turn the owner joins another network from the WiFi window with a wrong password (Q9TSTWRONG):
    four tries (the GUI log's 'try 1/4' .. 'try 4/4'), then the reason; /mnt/app_logs/wifi.txt written for it
    (network, supplicant) without the password; the radio back on its own network. The refusals of WEP, Enterprise,
    OWE, WPA3-only and hidden networks need such networks"""
    H.owner_gate("hands", "the owner joins another network with a wrong password on each radio")
    res = {}
    try:
        for n, r in _both(o):
            out = res[n] = {}
            mark = _log_mark(r)
            m0 = oa.ssh(r, "date -r /mnt/app_logs/wifi.txt +%s 2>/dev/null || echo 0").strip()
            with _hands(o), _silent(o, [n], "another network tried by the owner"):
                with o.step(f"{n}: the owner: another network, the wrong password; wifi.txt written") as s:
                    def written():
                        try:
                            m = oa.ssh(r, "date -r /mnt/app_logs/wifi.txt +%s 2>/dev/null || echo 0").strip()
                        except Refused:
                            return None
                        return m != m0 and m != "0"
                    _owner_wait(o, f"OWNER: {n.upper()} APP>WiFi: other network, Connect, password {WRONG_PW}, Done",
                                written, 1200, [r], every=10.0)
                    _back(o, n, "back on its own network", 900)
                    s.confirm("wifi.txt written")
            with o.step(f"{n}: four tries, the reason; wifi.txt without the password") as s:
                log = _log_since(r, mark)
                tries = re.findall(r"WiFi .*\(reason (\d+)\), try (\d)/4", log)
                txt = oa.ssh(r, "cat /mnt/app_logs/wifi.txt", 30)
                out.update(tries=[t for _, t in tries], reasons=sorted({x for x, _ in tries}),
                           network="network:" in txt, supplicant="== supplicant" in txt, password=WRONG_PW in txt)
                if "4" not in out["tries"] or not out["network"] or not out["supplicant"]:
                    raise Refused(f"{n}: tries {out['tries']}, wifi.txt network {out['network']} supplicant "
                                  f"{out['supplicant']}")
                if out["password"]:
                    raise Refused(f"{n}: /mnt/app_logs/wifi.txt holds the password typed")
                s.confirm(f"tries {out['tries']}, reasons {out['reasons']}, no password in wifi.txt")
        return True, f"a wrong password tried four times and its reason kept, without the password: {res}", res
    except (Refused, ConnectionError, OSError, subprocess.SubprocessError) as e:
        return False, f"{type(e).__name__}: {e}" if not isinstance(e, Refused) else str(e), res
    finally:
        oa.home_both(o)


def t_eth_no_gateway(o):
    """The owner cables a USB Ethernet adapter on one radio (the X6100, then the X6200) to a PC with a static address
    and sets the radio's Network page to Static with no gateway and no DNS: the cable connected with that address,
    WiFi still joined and the default route still WiFi's (the internet through it); then the owner puts DHCP back and
    unplugs it. DHCP without a server (its retry after 45 s) is not judged"""
    H.owner_gate("hands", "the owner cables a USB Ethernet adapter to a PC and sets the radio's Ethernet to Static")
    res = {}
    try:
        for n, r in _both(o):
            out = res[n] = {}
            with _hands(o):
                with o.step(f"{n}: the owner: the adapter cabled to a PC, Static, no gateway, no DNS") as s:
                    def static_up():
                        st, d = _web(r, "/api/network")
                        return d if isinstance(d, dict) and d.get("present") and d.get("connected") and not \
                            d.get("dhcp") and not d.get("gw") else None
                    d = _owner_wait(o, f"OWNER: {n.upper()}: USB Ethernet to a PC; web Network: Static, no gateway, no "
                                       f"DNS", static_up, 1200, [r], every=5.0)
                    out["eth"] = {k: d.get(k) for k in ("state", "iface", "dhcp")}
                    s.confirm(f"{out['eth']}")
                with o.step(f"{n}: WiFi still joined, its default route WiFi's") as s:
                    routes = oa.ssh(r, "ip route show default; iw dev wlan0 link | head -1")
                    out.update(default=[x.split(" dev ")[1].split()[0] for x in routes.splitlines() if " dev " in x],
                               wifi="Connected" in routes)
                    if not out["wifi"] or not out["default"] or any(x != "wlan0" for x in out["default"]):
                        raise Refused(f"{n}: with the cable: default routes {out['default']}, WiFi joined "
                                      f"{out['wifi']}")
                    s.confirm(f"default via {out['default']}, WiFi joined")
                with o.step(f"{n}: the owner puts DHCP back and unplugs") as s:
                    _owner_wait(o, f"OWNER: {n.upper()}: web Network back to DHCP, unplug the adapter",
                                lambda: (lambda d: isinstance(d, dict) and (not d.get("present") or d.get("dhcp")))(
                                    _web(r, "/api/network")[1]), 900, [r], every=5.0)
                    s.confirm("back")
        return True, f"a cable without a gateway kept WiFi for the internet: {res}", res
    except (Refused, ConnectionError, OSError, subprocess.SubprocessError) as e:
        return False, f"{type(e).__name__}: {e}" if not isinstance(e, Refused) else str(e), res
    finally:
        oa.home_both(o)


TETHER = r"""
for i in /sys/class/net/*; do d=$(basename $(readlink $i/device/driver 2>/dev/null) 2>/dev/null)
[ "$d" = rndis_host ] && echo "IF $(basename $i) $(ip -4 -o addr show $(basename $i) | awk '{print $4}')"; done
ip route show default
"""


def t_usb_tether(o):
    """The owner plugs an Android phone with USB tethering on into one radio's USB-A port (the X6100, then the X6200):
    an rndis_host interface with an address, the default route still WiFi's (the tethering never the default); then
    unplugged. The phone reaching the radio is the owner's to try"""
    H.owner_gate("hands", "the owner plugs an Android phone with USB tethering into each radio")
    res = {}
    try:
        for n, r in _both(o):
            out = res[n] = {}
            with _hands(o):
                with o.step(f"{n}: the owner plugs the phone, tethering on: an address on an rndis_host interface") \
                        as s:
                    def up():
                        got = oa.ssh(r, TETHER)
                        m = re.search(r"^IF (\S+) (\d+\.\d+\.\d+\.\d+/\d+)", got, re.M)
                        return (m.group(1), got) if m else None
                    iface, got = _owner_wait(o, f"OWNER: {n.upper()}: Android phone, USB tethering on, into USB-A",
                                             up, 900, [r], every=5.0)
                    default = [x.split(" dev ")[1].split()[0] for x in got.splitlines()
                               if x.startswith("default") and " dev " in x]
                    out.update(iface=iface, default=default)
                    if iface in default:
                        raise Refused(f"{n}: the tethering became the default route ({default})")
                    s.confirm(f"{iface} with an address; default via {default}")
                with o.step(f"{n}: the owner unplugs it") as s:
                    _owner_wait(o, f"OWNER: {n.upper()}: unplug the phone", lambda: not up(), 600, [r], every=5.0)
                    s.confirm("gone")
        return True, f"USB tethering gave each radio an address: {res}", res
    except (Refused, ConnectionError, OSError, subprocess.SubprocessError) as e:
        return False, f"{type(e).__name__}: {e}" if not isinstance(e, Refused) else str(e), res
    finally:
        oa.home_both(o)


# ==== The remote: a lost link, sessions, Funnel's limits, the spots, the base's silence ====

def t_link_drop(o):
    """On each radio's classic screen: a second connection of the bench's session takes control, holds BAND UP (which
    repeats while held) and its link goes without a release (no close frame): the radio lets the key go, the dial
    takes one band step at most and then stays, control is no longer that connection's; a new connection with the
    same session sends nothing by itself (the dial unchanged 3 s on). The dial and mode put back, both alike"""
    import orch_cable as oc
    res = {}
    try:
        for n, r in _both(o):
            out = res[n] = {}
            tok = _tok(r, "rx")
            with o.step(f"{n}: the classic screen, the dial as found") as s:
                oc.classic(r)
                f0, m0 = int(r.state.get("freq", 0)), int(r.state.get("mode", 2))
                s.confirm(f"{f0} Hz mode {m0}")
            with bench.transition():            # the band key moves this radio's dial alone: put back alike below
                try:
                    with o.step(f"{n}: BAND UP held by a second connection whose link goes: one step at most, then "
                                f"still, control let go") as s:
                        c = _raw(r.host, tok)
                        role = _role(c)
                        if not role or not role.startswith("role operate"):
                            raise Refused(f"{n}: the second connection's role {role!r}")
                        c.send("control take")
                        if not _until(c, lambda t: t.startswith("ctl ") and t.endswith(" 1"), 8):
                            raise Refused(f"{n}: the second connection did not get control")
                        seen, t0 = [], time.time()
                        c.send("key BAND_UP 1")
                        time.sleep(0.25)
                        _drop(c)
                        while time.time() - t0 < 5.0:
                            seen.append(int(r.state.get("freq", 0)))
                            time.sleep(0.1)
                        dist = list(dict.fromkeys(seen))
                        tail = set(seen[-15:])
                        out.update(dials=dist[:6], ctl_after=r.ctl_who)
                        if len(dist) > 2:
                            raise Refused(f"{n}: the band kept stepping after the link went: {dist[:6]}")
                        if len(tail) > 1:
                            raise Refused(f"{n}: the dial still moving 3.5 s after the link went: {sorted(tail)}")
                        if r.ctl_who == "browser bench-rx":
                            raise Refused(f"{n}: control still with the connection that went")
                        s.confirm(f"dials {dist}, control with {r.ctl_who}")
                    with o.step(f"{n}: a new connection with the same session: nothing replayed") as s:
                        fa = int(r.state.get("freq", 0))
                        c2 = _raw(r.host, tok)
                        _role(c2)
                        time.sleep(3.0)
                        c2.close()
                        if int(r.state.get("freq", 0)) != fa:
                            raise Refused(f"{n}: the dial moved {fa} -> {r.state.get('freq')} at a new connection")
                        s.confirm("the dial unchanged")
                finally:
                    r.take_control()
                    bench.ensure(r, {"freq": f0, "mode": m0})
                    oa.align(o, f0, m0)
        return True, f"a lost link let its key go on both, nothing replayed: {res}", res
    except (Refused, ConnectionError, OSError, subprocess.SubprocessError) as e:
        return False, f"{type(e).__name__}: {e}" if not isinstance(e, Refused) else str(e), res
    finally:
        oa.home_both(o)


SESS_F, TCI_F = "/mnt/remote_sessions.conf", "/mnt/tci_allowed.conf"
ADMIN_NAME, SUB_NAME, TCI_NAME = "bench-admin-cov", "bench-revoke-cov", "bench-cov"


def _doc_addr():
    """An address of RFC 5737's TEST-NET-1, kept for documentation: no machine's, a TCI client that never connects"""
    return "192.0.2.%d" % (100 + secrets.randbelow(100))


def _sessions(a, secs=5):
    line = _until(a, lambda t: t.startswith("sessions ["), secs)
    if not line:
        raise Refused("the admin's 'sessions' not answered")
    return json.loads(line[len("sessions "):])


def t_sessions_admin(o):
    """On each radio in turn: a test admin session, a test operator session and a TCI client allowed always (a
    documentation address) written into the files while its GUI is stopped (planned, one command; the files kept in
    /mnt/bench_backups); the admin's 'sessions' lists both and the TCI client ("tci":1); 'revoke N' on the operator's
    closes its open connection ('err session revoked') and its token then gives role view ('err unknown session');
    'revoke 99' -> 'err no such session'; 'revoke tci ADDR' takes the TCI client off the list, another address -> 'err
    no such TCI client'; the admin's 'unpair' ends its own. The files left without the test's lines"""
    res = {}
    try:
        for n, r in _both(o):
            out = res[n] = {}
            adm, sub, addr = secrets.token_hex(16), secrets.token_hex(16), _doc_addr()
            other = addr.rsplit(".", 1)[0] + ".99"
            now = int(time.time())
            add = (f"mkdir -p /mnt/bench_backups; cp -p {SESS_F} /mnt/bench_backups/remote_sessions.conf.cov "
                   f"2>/dev/null; cp -p {TCI_F} /mnt/bench_backups/tci_allowed.conf.cov 2>/dev/null; "
                   f"printf '%s\\t%s\\t2\\t0\\t%s\\t%s\\t-\\t0\\n' {adm} {ADMIN_NAME} {now} {now} >> {SESS_F}; "
                   f"printf '%s\\t%s\\t1\\t0\\t%s\\t%s\\t-\\t0\\n' {sub} {SUB_NAME} {now} {now} >> {SESS_F}; "
                   f"printf '%s\\t%s\\t%s\\t%s\\n' {addr} {TCI_NAME} {now} {now} >> {TCI_F}")
            a = None
            try:
                with o.step(f"{n}: a test admin, a test operator and a TCI client added (its GUI restarted)") as s:
                    _restart(o, n, "the sessions test's admin, operator and TCI client added", add)
                    s.confirm("restarted")
                with o.step(f"{n}: the admin lists both sessions and the TCI client") as s:
                    a = _raw(r.host, adm)
                    role = _role(a)
                    if not role or not role.startswith(f"role admin 0 {ADMIN_NAME}"):
                        raise Refused(f"{n}: the test admin's role {role!r}")
                    a.send("sessions")
                    lst = _sessions(a)
                    mine = [x for x in lst if x.get("name") == SUB_NAME]
                    tci = [x for x in lst if x.get("tci") == 1 and x.get("ip") == addr]
                    out.update(listed=len(lst), operator=bool(mine), tci=bool(tci))
                    if not mine or not tci:
                        raise Refused(f"{n}: 'sessions' lists the operator {bool(mine)}, the TCI client {bool(tci)}")
                    s.confirm(f"{len(lst)} entries, the operator n={mine[0]['n']}, the TCI client")
                with o.step(f"{n}: 'revoke N': its connection closed, its token view only; 'revoke 99' refused") as s:
                    b = _raw(r.host, sub)
                    rb = _role(b)
                    if not rb or not rb.startswith(f"role operate 0 {SUB_NAME}"):
                        raise Refused(f"{n}: the test operator's role {rb!r}")
                    a.send(f"revoke {mine[0]['n']}")
                    said = _until(b, lambda t: t.startswith("err "), 5)
                    gone = _closed(b, 5)
                    lst2 = _sessions(a)
                    c = _raw(r.host, sub)
                    err = _until(c, lambda t: t.startswith("err "), 5)
                    rc = _until(c, lambda t: t.startswith("role "), 3)
                    c.close()
                    a.send("revoke 99")
                    e99 = _until(a, lambda t: t.startswith("err "), 4)
                    out.update(said=said, closed=gone, still_listed=any(x.get("name") == SUB_NAME for x in lst2),
                               token=err, role_after=rc, revoke99=e99)
                    if said != "err session revoked" or not gone or out["still_listed"]:
                        raise Refused(f"{n}: revoked: said {said!r}, closed {gone}, listed {out['still_listed']}")
                    if not err or not err.startswith("err unknown session") or rc != "role view 0 -":
                        raise Refused(f"{n}: the revoked token: {err!r}, {rc!r}")
                    if e99 != "err no such session":
                        raise Refused(f"{n}: 'revoke 99' answered {e99!r}")
                    s.confirm(f"{said}, closed; the token {err!r}; {e99!r}")
                with o.step(f"{n}: 'revoke tci ADDR' forgets the TCI client; another address refused") as s:
                    a.send(f"revoke tci {addr}")
                    lst3 = _sessions(a)
                    a.send(f"revoke tci {other}")
                    eo = _until(a, lambda t: t.startswith("err "), 4)
                    out.update(tci_gone=not any(x.get("ip") == addr for x in lst3), other=eo)
                    if not out["tci_gone"] or eo != "err no such TCI client":
                        raise Refused(f"{n}: revoke tci: gone {out['tci_gone']}, another address {eo!r}")
                    s.confirm(f"forgotten; {eo!r}")
                with o.step(f"{n}: the admin's 'unpair': its connection ends, the files without the test's lines") as s:
                    a.send("unpair")
                    ended = _closed(a, 5)
                    left = oa.ssh(r, f"grep -c -e {ADMIN_NAME} -e {SUB_NAME} {SESS_F}; grep -c '^{addr}' {TCI_F}; true")
                    out.update(unpaired=ended, left=left.split())
                    if not ended or any(x != "0" for x in left.split()):
                        raise Refused(f"{n}: unpair closed {ended}; test lines left {left.split()}")
                    s.confirm("unpaired; the files clean")
            finally:
                if a is not None:
                    a.close()
                try:
                    left = oa.ssh(r, f"grep -c -e {ADMIN_NAME} -e {SUB_NAME} {SESS_F}; grep -c '^{addr}' {TCI_F}; "
                                     f"true").split()
                except Refused:
                    left = ["?"]
                if any(x != "0" for x in left):
                    _restart(o, n, "the sessions test's lines taken out",
                             f"sed -i -e '/{ADMIN_NAME}/d' -e '/{SUB_NAME}/d' {SESS_F}; sed -i '/^{addr}/d' {TCI_F}")
        return True, f"sessions revoked and TCI clients forgotten on both: {res}", res
    except (Refused, ConnectionError, OSError, subprocess.SubprocessError) as e:
        return False, f"{type(e).__name__}: {e}" if not isinstance(e, Refused) else str(e), res
    finally:
        oa.home_both(o)


FUNNEL_HDR = {"Tailscale-Funnel-Request": "?1"}


def _funnel(r, tok=None):
    """A connection marked as from Tailscale Funnel (as tailscaled marks them); its first text the auth when tok.
    None when refused at the handshake"""
    from remote_ws import Remote
    try:
        c = Remote(r.host, 50002, timeout=8, headers=FUNNEL_HDR)
    except (ConnectionError, OSError):
        return None
    if tok:
        c.send(f"auth {tok}")
    return c


def _hello(c, secs=4):
    return c is not None and _until(c, lambda t: t.startswith("hello "), secs) is not None


def t_funnel_two(o):
    """On each radio: two connections from the internet (the Funnel mark, the bench's key) are greeted; a third is
    refused; a connection from home is still taken beside them (the home network keeps two of the four); with one
    from the internet at work and one waiting for its key, a newcomer takes the waiting one's place (it goes at once,
    not after its 5 s)"""
    res = {}
    held = []
    try:
        for n, r in _both(o):
            out = res[n] = {}
            tok = _tok(r, "rx")
            mark = _log_mark(r)
            with o.step(f"{n}: two from the internet greeted, a third refused, one from home still taken") as s:
                f1, f2 = _funnel(r, tok), _funnel(r, tok)
                held += [f1, f2]
                g = [_hello(f1), _hello(f2)]
                f3 = _funnel(r, tok)
                held.append(f3)
                third = f3 is None or (not _hello(f3, 3) and _closed(f3, 2))
                home = _raw(r.host, tok)
                held.append(home)
                rh = _role(home)
                out.update(greeted=g, third_refused=third, home=rh)
                for c in held:
                    if c is not None:
                        c.close()
                held.clear()
                if not all(g) or not third or not rh or not rh.startswith("role operate"):
                    raise Refused(f"{n}: internet {g}, the third refused {third}, home {rh!r}")
                s.confirm(f"two greeted, the third refused, home {rh!r}")
            time.sleep(1.0)
            with o.step(f"{n}: one at work, one waiting for its key: a newcomer takes the waiting one's place") as s:
                f1 = _funnel(r, tok)
                held.append(f1)
                if not _hello(f1):
                    raise Refused(f"{n}: the first from the internet not greeted")
                f2 = _funnel(r)                     # no key yet
                held.append(f2)
                time.sleep(0.5)
                t0 = time.time()
                f3 = _funnel(r, tok)
                held.append(f3)
                ok3 = _hello(f3)
                gone2 = f2 is not None and _closed(f2, 2.0)
                out.update(newcomer=ok3, waiting_dropped=gone2, dropped_s=round(time.time() - t0, 1))
                for c in held:
                    if c is not None:
                        c.close()
                held.clear()
                if not ok3 or not gone2:
                    raise Refused(f"{n}: newcomer greeted {ok3}, the waiting one dropped {gone2}")
                s.confirm(f"the waiting one dropped in {out['dropped_s']} s, the newcomer greeted")
            with o.step(f"{n}: the GUI log says why the third was refused") as s:
                log = _log_since(r, mark)
                out["log"] = "two from the internet already" in log
                if not out["log"]:
                    raise Refused(f"{n}: no 'two from the internet already' in the GUI log")
                s.confirm("said")
        return True, f"at most two from the internet on both, home kept its two: {res}", res
    except (Refused, ConnectionError, OSError, subprocess.SubprocessError) as e:
        return False, f"{type(e).__name__}: {e}" if not isinstance(e, Refused) else str(e), res
    finally:
        for c in held:
            if c is not None:
                c.close()
        oa.home_both(o)


FUNNEL_NOTE_PARTS = ("Funnel paused", "paused 10 min", "wrong keys from", "Tailscale Funnel")   # remote_server.c:762


def t_funnel_pause(o):
    """On each radio: ten connections from the internet with wrong keys, each told 'err unknown session' and closed;
    the eleventh with the bench's good key refused; the radio says 'Tailscale Funnel paused 10 min' (its message, and
    on its screen) and its log the pause; a connection from home still taken. The pause ended by a GUI restart
    (planned), the good key over Funnel greeted again"""
    res = {}
    try:
        for n, r in _both(o):
            out = res[n] = {}
            tok = _tok(r, "rx")
            mark, t0 = _log_mark(r), time.time()
            with o.step(f"{n}: ten wrong keys from the internet, each refused and closed") as s:
                bad = []
                for k in range(10):
                    c = _funnel(r, secrets.token_hex(16))
                    e = _until(c, lambda t: t.startswith("err "), 4) if c else "refused at the handshake"
                    if c is None or not str(e).startswith("err unknown session") or not _closed(c, 3):
                        bad.append((k, e))
                    if c is not None:
                        c.close()
                if bad:
                    raise Refused(f"{n}: wrong keys not refused as they should be: {bad[:3]}")
                s.confirm("ten refused")
            with o.step(f"{n}: the eleventh with a good key refused; 'Funnel paused 10 min' said and shown; home "
                        f"taken") as s:
                # the note is up 15 s from the tenth wrong key (PAIR_SHOW_MS) and scrolls: wider than its box, a
                # picture holds a part of it ('l paused 10 min: wrong keys from the', 11-28): read first (the
                # eleventh's refusal takes up to 5 s), three pictures, any distinctive part of it
                shown = False
                for k in range(3):
                    p = oa.shot(o, r, f"funnel paused {k + 1}")
                    txt = oa.ocr(p, psm=6) + oa.ocr(p, psm=11)
                    if any(oa.ocr_has(txt, w) for w in FUNNEL_NOTE_PARTS):
                        shown = True
                        break
                    time.sleep(1.0)
                c = _funnel(r, tok)
                refused = c is None or (not _hello(c, 3) and _closed(c, 2))
                if c is not None:
                    c.close()
                said = oa.wait_msg(r, t0, r"Tailscale Funnel paused 10 min", 6)
                home = _raw(r.host, tok)
                rh = _role(home)
                home.close()
                log = _log_since(r, mark)
                out.update(eleventh_refused=refused, said=said, shown=shown, home=rh,
                           log="Tailscale Funnel paused 10 min after 10 wrong keys" in log)
                if not refused or not rh or not rh.startswith("role operate") or not out["log"]:
                    raise Refused(f"{n}: good key refused {refused}, home {rh!r}, the log {out['log']}")
                s.confirm(f"refused; {said!r}; on the screen {shown}; home {rh!r}")
            with o.step(f"{n}: a GUI restart ends the pause: the good key over Funnel greeted") as s:
                _restart(o, n, "Funnel's pause ended after the wrong-key test")
                c = _funnel(r, tok)
                ok = _hello(c)
                if c is not None:
                    c.close()
                out["after_restart"] = ok
                if not ok:
                    raise Refused(f"{n}: the good key over Funnel still refused after the restart")
                s.confirm("greeted")
        bad = [n for n, x in res.items() if not x.get("shown")]
        if bad:
            return None, f"the pause worked on both; its note not read on the screen of {bad}: look: {res}", res
        return True, f"ten wrong keys paused Funnel on both, home unaffected: {res}", res
    except (Refused, ConnectionError, OSError, subprocess.SubprocessError) as e:
        return False, f"{type(e).__name__}: {e}" if not isinstance(e, Refused) else str(e), res
    finally:
        oa.home_both(o)


HAM = [(1800000, 2000000), (3500000, 4000000), (7000000, 7300000), (10100000, 10150000), (14000000, 14350000),
       (18068000, 18168000), (21000000, 21450000), (24890000, 24990000), (28000000, 29700000), (50000000, 54000000)]


def t_panel_spots(o):
    """With each radio's DX cluster link connected (GET /api/cluster/link): a Panel connection ('panel 1') gets 'spots
    [...]' as the radio filters them, newest first (ages rising), each with frequency, call, mode, age, spotter,
    comment and alert, again on change at most every 3 s; 'set freq' to a spot's frequency (an amateur band's) tunes
    both radios there"""
    H.owner_gate("internet", "the radios' DX cluster link over the internet")
    res = {}
    try:
        spots_all = []
        for n, r in _both(o):
            out = res[n] = {}
            with o.step(f"{n}: the cluster connected; 'spots [...]' to a Panel connection, newest first") as s:
                st, link = _web(r, "/api/cluster/link")
                if not isinstance(link, dict) or link.get("state") != "connected":
                    raise Refused(f"{n}: the cluster link {_short(link, 100)} (APP > Cluster / the web Cluster page)")
                c = _raw(r.host, _tok(r, "rx"))
                _role(c)
                c.send("panel 1")
                lines, end = [], time.time() + 45
                while time.time() < end:
                    t = c.recv(timeout=0.5)
                    if t and t.startswith("spots ["):
                        lines.append((time.time(), json.loads(t[len("spots "):])))
                    if not c.alive:
                        break
                c.close()
                full = [x for _, x in lines if x]
                if not full:
                    raise Refused(f"{n}: {len(lines)} 'spots' lines in 45 s, none with a spot")
                sp = full[-1]
                keys_ok = all({"f", "c", "m", "a", "s", "k", "al"} <= set(x) for x in sp)
                ages = [x["a"] for x in sp]
                gaps = [round(b - a, 1) for (a, _), (b, _) in zip(lines[1:], lines[2:])]
                out.update(lines=len(lines), spots=len(sp), keys=keys_ok, newest_first=ages == sorted(ages),
                           min_gap=min(gaps) if gaps else None)
                if not keys_ok or ages != sorted(ages):
                    raise Refused(f"{n}: spots' fields {keys_ok}, ages {ages[:8]} (newest first wanted)")
                if gaps and min(gaps) < 2.8:
                    raise Refused(f"{n}: spots lines {min(gaps)} s apart (at most every 3 s)")
                spots_all += [x for x in sp if any(lo <= x["f"] <= hi for lo, hi in HAM)]
                s.confirm(f"{len(sp)} spots, newest first, lines >= {out['min_gap']} s apart")
        with o.step("'set freq' to a spot's frequency on both: tuned there") as s:
            if not spots_all:
                raise Refused("no spot in an amateur band to tune to")
            f = int(spots_all[0]["f"])
            o.both({"freq": f})
            got = {n: int(r.state.get("freq", 0)) for n, r in _both(o)}
            res["tuned"] = got
            if any(v != f for v in got.values()):
                raise Refused(f"tuned to a spot's {f}: {got}")
            s.confirm(f"both on {f} Hz")
        return True, f"the spots as the radios filter them, newest first; a spot tuned: {res}", res
    except (Refused, ConnectionError, OSError, subprocess.SubprocessError) as e:
        return False, f"{type(e).__name__}: {e}" if not isinstance(e, Refused) else str(e), res
    finally:
        oa.home_both(o)


def t_ptt_no_base(o):
    """The owner stops one radio's base from sending (the X6100, then the X6200): with its transmitter locked (the
    Sentry's A: nothing can key) a PTT from the remote is answered 'err ptt: no data from the base' once the base is
    silent; the owner lets it send again (the S-meter moving again)"""
    H.owner_gate("hands", "the owner stops each radio's base from sending, then lets it send again")
    res = {}
    try:
        for n, r in _both(o):
            out = res[n] = {}
            with o.step(f"{n}: the Sentry's A, the transmitter locked") as s:
                bench.open_page(r, "A")
                if r.state.get("rxo") != 1:
                    bench.arm(r, False)
                if r.state.get("rxo") != 1 or r.tx:
                    raise Refused(f"{n}: not locked (rxo {r.state.get('rxo')}, tx {r.tx})")
                s.confirm("locked")
            with _hands(o):
                with o.step(f"{n}: the owner stops the base; the PTT refused 'no data from the base'") as s:
                    def refused():
                        n0 = len(r.errs)
                        r.send(f"key PTT 1 {o.hold()}")
                        time.sleep(1.0)
                        r.send("key PTT 0")
                        if r.tx:
                            r.stop()
                            raise SystemExit
                        return next((e for e in r.errs[n0:] if e.startswith("ptt: no data from the base")), None)
                    try:
                        e = _owner_wait(o, f"OWNER: stop {n.upper()}'s base from sending (PTT refused till then)",
                                        refused, 300, [r], every=3.0)
                    except SystemExit:
                        raise Refused(f"{n} WENT ON THE AIR with its transmitter locked")
                    out["refused"] = e
                    s.confirm(e)
                with o.step(f"{n}: the owner lets the base send again: the S-meter moving") as s:
                    def moving():
                        a = r.meter
                        time.sleep(3.0)
                        return r.meter is not None and r.meter != a
                    _owner_wait(o, f"OWNER: let {n.upper()}'s base send again", moving, 600, [r], every=1.0)
                    s.confirm("moving")
        return True, f"the PTT refused while the base was silent: {res}", res
    except (Refused, ConnectionError, OSError, subprocess.SubprocessError) as e:
        return False, f"{type(e).__name__}: {e}" if not isinstance(e, Refused) else str(e), res
    finally:
        for r in o.r.values():
            r.send("key PTT 0")
        oa.home_both(o)


# ==== The direction finder: its IQ server and its web page (df-iq-server, df-iq-hw-slew, web-df-*) ====

DF_EXTRA = ("nsrc", "fb", "smooth", "log", "heading", "cal", "mask", "rate", "gain", "sql", "bw", "kind", "size_mm")
FS_OF_RATE = {0: 83333, 1: 64000, 2: 64000, 3: 66667}       # df_chan.c: the channel rate at each Kraken rate
IQ_SYNC = 0x2bf7b95a


def _dfj(r):
    """GET /api/df once loaded, its GPS part kept out of what is said (the owner's position) unless asked"""
    for _ in range(6):
        st, d = _web(r, "/api/df")
        if st == 200 and isinstance(d, dict) and d.get("loaded"):
            return d
        time.sleep(0.5)
    raise Refused(f"{r.name}: GET /api/df never loaded")


def _dfset(r, key, val, want=200):
    st, ans = _web(r, "/api/df/set", "POST", {"key": key, "val": val})
    if want is not None and st != want:
        raise Refused(f"{r.name}: df set {key}={val}: {st} {_msg(ans)} (wanted {want})")
    return st, ans


def _df_cfg(r):
    return _dfj(r).get("cfg", {})


def _df_pid(r):
    return oa.ssh(r, "pidof x6x00-df; true").strip()


@contextlib.contextmanager
def _df_on(o, n, synth=True, page=True):
    """n's page I open (the direction finder's daemon running), on the test source (/mnt/df_synth: x6x00-df -T, five
    synthetic channels, a carrier on the target) or the Kraken; after: page A, the source file as found, the daemon
    gone, every DF setting put back through the web API (the target first) and /mnt/df_array.txt byte for byte"""
    import suite_cover_b as cb
    r = o.r[n]
    d0 = _dfj(r)
    c0 = d0.get("cfg", {})
    keep = {k: c0.get(k) for k in DF_EXTRA}
    tg0 = [t.get("hz") or 0 for t in c0.get("tg", [])]
    ant0 = d0.get("arr", {}).get("ant")
    with oa.file_kept(r, "/mnt/df_synth", "/mnt/df_array.txt"):
        oa.ssh(r, "touch /mnt/df_synth" if synth else "rm -f /mnt/df_synth")
        try:
            if page:
                r.take_control()
                r.send("open sentry I")
                r.wait("page I (the direction finder)", lambda: oa.win(r).lower().startswith("direction"), 10)
                if synth:
                    _until_true(f"{n}: the test source's estimates", lambda: (lambda d: d.get("connected") and
                                                                              "do" in d)(_dfj(r)), 20, 0.8)
            yield r
        finally:
            if page:
                bench.open_page(r, "A")
            end = time.time() + 30
            while time.time() < end and _df_pid(r):
                time.sleep(1.0)
            try:
                if ant0 is not None and _dfj(r).get("arr", {}).get("ant") != ant0:
                    _dfset(r, "ant", int(ant0), None)
                cb.df_restore(_ip(r), {k: c0.get(k) for k in cb.DF_KEEP}, tg0)
                cur = _df_cfg(r)
                for k in DF_EXTRA:              # the layout first, its size after it
                    if keep.get(k) is not None and cur.get(k) != keep[k]:
                        _dfset(r, k, keep[k], None)
            except Refused as e:
                o.st.ev(f"{n}: DF settings not all put back: {e}", "bad")


def _page_i_text(o, r, label):
    p = oa.shot(o, r, label)
    return (oa.ocr(p, psm=11) + "\n" + oa.ocr(p, psm=6, stretch=True)).upper()


PAGE_I_HEAD = (0, 22, 800, 44)          # page I's second title line: source, DAEMON, B, time, CPU, IQ CLIENT (app_df.c)
PAGE_I_TARGET = (368, 78, 795, 101)     # TARGET AND BEARING's first line: '<MHz> MHZ  <width>K ... <state>'
PAGE_I_CAPTION = (368, 150, 795, 174)   # the middle box's caption: ARRAY AGAINST THE BAND, or OTHER TARGETS (F1 TUNE)


def _page_i_read(o, r, label):
    """Page I's picture read: {'all': the whole screen, 'head': its second title line, 'target': the target's line,
    'caption': the middle box's caption}, upper case, the small boxes each read at a few scales. The whole screen
    alone missed them (2026-11-28: 'IQ CLIENT' read 'TQ CLIENT' / '10 CLIENT', the target's line not at all, its
    slashed zeros 8, 9, 4, a, @: compare numbers with _ocr_number)"""
    p = oa.shot(o, r, label)
    return {"all": (oa.ocr(p, psm=11) + "\n" + oa.ocr(p, psm=6, stretch=True)).upper(),
            "head": "\n".join(oa.ocr(p, box=PAGE_I_HEAD, psm=7, scale=k) for k in (2, 3, 4)).upper(),
            "target": "\n".join(oa.ocr(p, box=PAGE_I_TARGET, psm=7, scale=k) for k in (2, 3, 4)).upper(),
            "caption": "\n".join(oa.ocr(p, box=PAGE_I_CAPTION, psm=7, scale=k) for k in (2, 3)).upper()}


def _page_i_mhz(rd, mhz):
    """Whether page I's reading shows the target mhz ('446.0000', fmt_mhz's four places)"""
    return _ocr_number(mhz, rd["target"]) or _ocr_number(mhz, rd["all"])


def _page_i_client(rd):
    """Whether page I's title line says IQ CLIENT (the only CLIENT it writes there)"""
    return "CLIENT" in oa.squash(rd["head"]) or "IQ CLIENT" in rd["all"].replace("0", "O")


def _recvn(s, n):
    b = b""
    while len(b) < n:
        d = s.recv(min(65536, n - len(b)))
        if not d:
            raise ConnectionError(f"closed after {len(b)} of {n} bytes")
        b += d
    return b


def _iq_frame(s, req):
    """One frame of the IQ server: its header's fields, and the payload's length and first samples"""
    s.sendall(req)
    h = _recvn(s, 1024)
    f = {"sync": struct.unpack_from("<I", h, 0)[0], "type": struct.unpack_from("<I", h, 4)[0],
         "hw": h[8:24].split(b"\0")[0].decode(errors="replace"), "chs": struct.unpack_from("<I", h, 28)[0],
         "rf": struct.unpack_from("<Q", h, 40)[0], "adc": struct.unpack_from("<Q", h, 48)[0],
         "fs": struct.unpack_from("<Q", h, 56)[0], "cpi": struct.unpack_from("<I", h, 64)[0],
         "idx": struct.unpack_from("<I", h, 84)[0], "bits": struct.unpack_from("<I", h, 100)[0],
         "gain": struct.unpack_from("<I", h, 108)[0], "ver": struct.unpack_from("<I", h, 1020)[0]}
    if f["type"] in (0, 3) and f["chs"] and f["cpi"]:
        body = _recvn(s, f["chs"] * f["cpi"] * 8)
        f["payload"] = len(body)
        f["finite"] = all(math.isfinite(v) for v in struct.unpack_from("<16f", body, 0))
    return f


def _iq_data(s, first=b"streaming", tries=8):
    """The first frame with samples (the server sends a header alone till its streams run)"""
    f = _iq_frame(s, first)
    for _ in range(tries):
        if f["type"] in (0, 3):
            return f
        f = _iq_frame(s, b"IQDownload")
    raise Refused(f"the IQ server sent only empty frames ({f})")


def _ctl(s, cmd, arg=b""):
    s.sendall((cmd + arg).ljust(128, b"\0"))
    return _recvn(s, 128)[:4]


def t_df_iq_server(o):
    """On each radio, page I on the test source: the IQ server answers Heimdall's protocol. Port 5000: 'streaming'
    gets a frame (sync 0x2bf7b95a, the 'k5' hardware, 5 channels, 32-bit samples, header version 7, the channel rate as
    the Kraken's rate gives it (64 kS/s at 1.024 MS/s), rf_center_freq the target, the payload channels x CPI x 8 bytes
    of finite floats); 'IQDownload' the next; the page says IQ CLIENT and /api/df iq.client 1; a second client waits
    (one at a time). Port 5001: FREQ retunes (FNSD; the target follows and FOLLOW goes off, the next frame there), a
    FREQ outside 24-1766 MHz FAIL, INIT/AGC/GAIN FNSD. Page I closed: port 5000 refused"""
    res = {}
    try:
        for n, r in _both(o):
            out = res[n] = {}
            ip = _ip(r)
            with _df_on(o, n):
                with o.step(f"{n}: port 5000: 'streaming', a frame as Heimdall's; IQDownload, the next") as s:
                    cfg = _df_cfg(r)
                    s5 = socket.create_connection((ip, 5000), 6)
                    s5.settimeout(12)
                    try:
                        f1 = _iq_data(s5)
                        f2 = _iq_frame(s5, b"IQDownload")
                        want_fs = FS_OF_RATE.get(cfg.get("rate"))
                        out.update(frame={k: f1[k] for k in ("sync", "hw", "chs", "fs", "rf", "bits", "ver", "cpi")},
                                   payload=f1.get("payload"), finite=f1.get("finite"), next_idx=(f1["idx"], f2["idx"]))
                        bad = []
                        if f1["sync"] != IQ_SYNC or f1["hw"] != "k5" or f1["chs"] != 5 or f1["bits"] != 32 or \
                                f1["ver"] != 7:
                            bad.append("header")
                        if want_fs and f1["fs"] != want_fs:
                            bad.append(f"sampling_freq {f1['fs']} (rate {cfg.get('rate')}: {want_fs})")
                        if f1["rf"] != cfg.get("target"):
                            bad.append(f"rf_center_freq {f1['rf']}, the target {cfg.get('target')}")
                        if f1.get("payload") != f1["chs"] * f1["cpi"] * 8 or not f1.get("finite"):
                            bad.append("payload")
                        if f2["idx"] <= f1["idx"]:
                            bad.append("the next frame not newer")
                        if bad:
                            raise Refused(f"{n}: the IQ frame: {bad} ({out['frame']})")
                        s.confirm(f"{f1['chs']} channels at {f1['fs']} S/s around {f1['rf']} Hz")
                        with o.step(f"{n}: IQ CLIENT on page I and in /api/df; a second client waits") as s2:
                            iq = _until_true(f"{n}: iq.client", lambda: (lambda d: d.get("iq") if (d.get("iq") or {})
                                                                         .get("client") else None)(_dfj(r)), 6, 0.5)
                            rd = _page_i_read(o, r, "page I with an IQ client")
                            x = socket.create_connection((ip, 5000), 6)
                            x.settimeout(3)
                            try:
                                x.sendall(b"streaming")
                                try:
                                    waited = not x.recv(16)
                                except socket.timeout:
                                    waited = True
                            finally:
                                x.close()
                            out.update(iq=iq, shown=_page_i_client(rd), second_waited=waited)
                            if not waited:
                                raise Refused(f"{n}: a second IQ client was served beside the first")
                            if not out["shown"]:
                                raise Refused(f"{n}: page I does not say IQ CLIENT")
                            s2.confirm("IQ CLIENT; the second waited")
                        with o.step(f"{n}: port 5001: FREQ retunes, FOLLOW off; outside the range FAIL; INIT, AGC, "
                                    f"GAIN") as s3:
                            c5 = socket.create_connection((ip, 5001), 6)
                            c5.settimeout(10)
                            try:
                                st_f, _ = _dfset(r, "follow", 1, None)
                                hz = int(cfg.get("target") or 446000000) + 100000
                                ans = _ctl(c5, b"FREQ", struct.pack("<Q", hz))
                                after = _until_true(f"{n}: the target on {hz}", lambda: (lambda c: c if c.get("target")
                                                                                         == hz else None)(_df_cfg(r)),
                                                    8, 0.5)
                                f3 = _iq_frame(s5, b"IQDownload")
                                for _ in range(10):
                                    if f3["rf"] == hz:
                                        break
                                    f3 = _iq_frame(s5, b"IQDownload")
                                fail = _ctl(c5, b"FREQ", struct.pack("<Q", 20000000))
                                rest = [_ctl(c5, b"INIT"), _ctl(c5, b"AGC "), _ctl(c5, b"GAIN",
                                                                                 struct.pack("<I", f1["gain"]))]
                                c5.sendall(b"EXIT".ljust(128, b"\0"))
                            finally:
                                c5.close()
                            rd = _page_i_read(o, r, "page I after FREQ")
                            mhz = f"{hz // 1000000}.{(hz % 1000000) // 100:04d}"
                            out.update(freq=ans, follow=after.get("follow"), follow_set=st_f, next_rf=f3["rf"] == hz,
                                       outside=fail, others=rest, page_shows=_page_i_mhz(rd, mhz),
                                       tuned=(_dfj(r).get("iq") or {}).get("tuned"))
                            if ans != b"FNSD" or after.get("follow") != 0 or not out["next_rf"]:
                                raise Refused(f"{n}: FREQ: {ans!r}, follow {after.get('follow')}, the next frame there "
                                              f"{out['next_rf']}")
                            if fail != b"FAIL" or any(x != b"FNSD" for x in rest):
                                raise Refused(f"{n}: FREQ 20 MHz {fail!r}; INIT/AGC/GAIN {rest}")
                            if not out["page_shows"]:
                                raise Refused(f"{n}: page I does not show {mhz} MHZ after FREQ")
                            s3.confirm(f"FNSD, target {hz}, follow 0, tuned {out['tuned']}; 20 MHz FAIL")
                    finally:
                        s5.close()
            with o.step(f"{n}: page I closed: port 5000 refused") as s:
                try:
                    socket.create_connection((ip, 5000), 4).close()
                    out["closed"] = False
                except OSError:
                    out["closed"] = True
                if not out["closed"]:
                    raise Refused(f"{n}: port 5000 still open with page I closed")
                s.confirm("refused")
        return True, f"the IQ server as Heimdall's on both: {res}", res
    except (Refused, OSError, ConnectionError, struct.error) as e:
        return False, f"{type(e).__name__}: {e}" if not isinstance(e, Refused) else str(e), res
    finally:
        oa.home_both(o)


def t_df_iq_slew(o):
    """On the radio with a KrakenSDR (/api/df present, its five sticks): page I on the Kraken, an IQ client reading
    frames for 40 s: /tmp/x6x00-df.log shows the sticks lined up in hardware ('slew N: from CH1 ...' rounds, then
    'slew: in line ( ... )' every stick under 0.03 sample), not 'after 3 rounds'"""
    res = {}
    n = None
    for m, r in _both(o):               # read only: a radio without one is the owner's to plug in, NOT RUN (11-28)
        d = _dfj(r)
        res[m] = {"present": d.get("present")}
        if d.get("present") and n is None:
            n = m
    if n is None:
        seen = ", ".join(f"{m} {x.get('present')}" for m, x in res.items())
        raise Refused(f"needs the owner's word: the KrakenSDR plugged in to a radio's HOST port, its five sticks "
                      f"(/api/df present: {seen})")
    try:
        r, out, ip = o.r[n], res[n], _ip(o.r[n])
        with _df_on(o, n, synth=False):
            with o.step(f"{n}: page I on the Kraken: five channels, calibrating or tracking") as s:
                d = _until_true(f"{n}: the Kraken's five channels", lambda: (lambda d: d if (d.get("st") or {}).get(
                    "nch") == 5 and (d.get("st") or {}).get("state") in ("LISTENING", "TRACKING", "HOLD",
                                                                         "CALIBRATING") else None)(_dfj(r)), 60, 1.0)
                out["state"] = d["st"].get("state")
                s.confirm(out["state"])
            with o.step(f"{n}: an IQ client 40 s: the slew rounds end in line") as s:
                size0 = int(oa.ssh(r, "wc -c < /tmp/x6x00-df.log 2>/dev/null || echo 0").split()[0])
                s5 = socket.create_connection((ip, 5000), 6)
                s5.settimeout(12)
                try:
                    _iq_data(s5)
                    end = time.time() + 40
                    while time.time() < end:
                        _iq_frame(s5, b"IQDownload")
                        time.sleep(0.3)
                finally:
                    s5.close()
                log = oa.ssh(r, f"tail -c +{size0 + 1} /tmp/x6x00-df.log", 30)
                rounds = re.findall(r"slew (\d+): from(.*)", log)
                inline = re.findall(r"slew: in line \((.*)\)", log)
                taus = [abs(float(v)) for v in re.findall(r"CH\d ([+-]\d+\.\d+)", inline[-1])] if inline else []
                out.update(rounds=len(rounds), in_line=bool(inline), worst=max(taus) if taus else None,
                           gave_up="slew: after 3 rounds" in log)
                if out["gave_up"] or not inline or not taus or max(taus) >= 0.03:
                    raise Refused(f"{n}: the slew: {len(rounds)} rounds, in line {bool(inline)}, worst {out['worst']}, "
                                  f"gave up {out['gave_up']} ({_short(log[-200:], 200)!r})")
                s.confirm(f"{len(rounds)} rounds, in line, worst {max(taus):.3f} sample")
        return True, f"the Kraken's sticks lined up in hardware under an IQ client: {res}", res
    except (Refused, OSError, ConnectionError) as e:
        return False, str(e), res
    finally:
        oa.home_both(o)


def _band_index(d, name):
    return next((i for i, b in enumerate(d.get("lists", {}).get("bands", [])) if str(b[0]).upper() == name), None)


def t_web_df_controls(o):
    """On each radio, page I on the test source, the web DF page's Tune driven by the calls it makes (POST
    /api/df/set as df.html sends them): with the antennas 24-1766 MHz, 24.000 and 1766.000 MHz typed taken and 23.9 /
    1767 MHz refused (409); 446.0000 MHz shown on page I; channel + and - one step (the band's); the 70 CM preset
    within the band; FOLLOW and AUTO read back (FOLLOW where the VFO is in the antennas' range); each width; Other
    targets: one typed (OTHER TARGETS on page I), 'Watch the target too' (the target itself), a shift-click's, then
    cleared. The page's own buttons and the spectrum's click are not pressed: their calls are"""
    res = {}
    try:
        for n, r in _both(o):
            out = res[n] = {}
            with _df_on(o, n):
                with o.step(f"{n}: typed 24-1766 MHz taken, outside refused; 446.0000 MHz on page I") as s:
                    _dfset(r, "ant", 1)
                    got = {}
                    for hz, want in ((24000000, 200), (1766000000, 200), (23900000, 409), (1767000000, 409)):
                        st, _ = _dfset(r, "target", hz, None)
                        got[hz] = st
                    _dfset(r, "target", 446000000)
                    time.sleep(2.0)
                    rd = _page_i_read(o, r, "page I 446 MHz")
                    out.update(typed=got, shown=_page_i_mhz(rd, "446.0000"))
                    if got != {24000000: 200, 1766000000: 200, 23900000: 409, 1767000000: 409}:
                        raise Refused(f"{n}: typed targets answered {got}")
                    if not out["shown"]:
                        raise Refused(f"{n}: page I does not show 446.0000 MHZ")
                    s.confirm(f"{got}; 446.0000 shown")
                with o.step(f"{n}: channel + and -, the 70 CM preset, FOLLOW, AUTO, each width") as s:
                    d = _dfj(r)
                    c = d["cfg"]
                    band = c.get("band", -1)
                    step = d["lists"]["bands"][band][2] if band is not None and band >= 0 else \
                        d["lists"]["bws"][c.get("bw", 2)]
                    _dfset(r, "target", c["target"] + step)
                    up = _df_cfg(r)["target"]
                    _dfset(r, "target", up - step)
                    i70 = _band_index(d, "70 CM")
                    if i70 is None:
                        raise Refused(f"{n}: no 70 CM preset in {[b[0] for b in d['lists']['bands']]}")
                    _dfset(r, "band", i70)
                    c2 = _df_cfg(r)
                    lo = d["lists"]["bands"][i70][1]
                    fol = {}
                    for v in (1, 2, 0):
                        st, _ = _dfset(r, "follow", v, None)
                        fol[v] = (st, _df_cfg(r).get("follow"))
                    _dfset(r, "auto", 1)
                    auto_on = _df_cfg(r).get("auto")
                    _dfset(r, "auto", 0)
                    widths = {}
                    for i in range(len(d["lists"]["bws"])):
                        _dfset(r, "bw", i)
                        widths[i] = _df_cfg(r).get("bw")
                    out.update(step=step, up=up - c["target"], band=(c2.get("band"), c2.get("target")), follow=fol,
                               auto=auto_on, widths=widths)
                    bad = []
                    if up - c["target"] != step:
                        bad.append(f"channel + moved {up - c['target']}, the step {step}")
                    if c2.get("band") != i70 or abs(c2.get("target", 0) - lo) > 0.05 * lo:
                        bad.append(f"70 CM preset: band {c2.get('band')}, target {c2.get('target')}")
                    if any(st == 200 and v != got for v, (st, got) in fol.items()) or fol[0] != (200, 0):
                        bad.append(f"FOLLOW {fol}")
                    if not auto_on:
                        bad.append("AUTO not on")
                    if any(i != v for i, v in widths.items()):
                        bad.append(f"widths {widths}")
                    if bad:
                        raise Refused(f"{n}: {bad}")
                    s.confirm(f"step {step}, 70 CM, follow {fol}, auto, {len(widths)} widths")
                with o.step(f"{n}: other targets: typed, the target too, a shift-click's; OTHER TARGETS; cleared") as s:
                    tgt = _df_cfg(r)["target"]
                    _dfset(r, "tg2", tgt + 200000)
                    _dfset(r, "tg3", tgt)
                    _dfset(r, "tg4", tgt - 150000)
                    hz = [t.get("hz") for t in _df_cfg(r).get("tg", [])]
                    time.sleep(1.5)
                    rd = _page_i_read(o, r, "page I other targets")
                    shown = oa.ocr_has(rd["caption"], "OTHER TARGETS") or "OTHER TARGETS" in rd["all"].replace("0", "O")
                    for k in ("tg2", "tg3", "tg4"):
                        _dfset(r, k, 0)
                    left = [t.get("hz") for t in _df_cfg(r).get("tg", [])]
                    out.update(targets=hz, shown=shown, cleared=left)
                    if hz[:3] != [tgt + 200000, tgt, tgt - 150000] or not shown or any(left):
                        raise Refused(f"{n}: other targets {hz}, OTHER TARGETS shown {shown}, cleared {left}")
                    s.confirm("three set and shown, cleared")
        return True, f"the web DF Tune's calls on both: {res}", res
    except (Refused, ConnectionError, OSError, subprocess.SubprocessError) as e:
        return False, f"{type(e).__name__}: {e}" if not isinstance(e, Refused) else str(e), res
    finally:
        oa.home_both(o)


def t_web_df_settings(o):
    """On each radio, page I on the test source: Sources 2 gives two sources (cfg.nsrc 2, the estimate's peaks two, page
    I's picture kept: its main needle and the other source's mark); forward-backward averaging and smoothing (web only),
    the rate, the gain, the squelch, the calibrate interval, the antennas in use and the heading each set and read
    back, all put back"""
    res = {}
    try:
        for n, r in _both(o):
            out = res[n] = {}
            with _df_on(o, n):
                with o.step(f"{n}: Sources 2: two sources") as s:
                    _dfset(r, "nsrc", 2)
                    d = _until_true(f"{n}: two sources in the estimate", lambda: (lambda d: d if len((d.get("do") or {})
                                    .get("peaks") or []) >= 2 or (d.get("do") or {}).get("nsrc") == 2 else None)(
                        _dfj(r)), 15, 1.0)
                    oa.shot(o, r, "page I sources 2")
                    out.update(nsrc=d["cfg"].get("nsrc"), peaks=len((d.get("do") or {}).get("peaks") or []))
                    if out["nsrc"] != 2:
                        raise Refused(f"{n}: Sources reads {out['nsrc']}")
                    s.confirm(f"nsrc 2, {out['peaks']} peaks")
                with o.step(f"{n}: averaging, smoothing, rate, gain, squelch, calibrate, antennas, heading read back") \
                        as s:
                    c = _df_cfg(r)
                    want = {"fb": 1 - int(c.get("fb") or 0), "smooth": 2 if c.get("smooth") != 2 else 3,
                            "rate": 2 if c.get("rate") != 2 else 1, "gain": (int(c.get("gain") or 15) + 1) % 29,
                            "sql": 12 if c.get("sql") != 12 else 14, "cal": 2 if c.get("cal") != 2 else 3,
                            "mask": 0x0f if c.get("mask") != 0x0f else 0x1f, "heading": 90 if c.get("heading") != 90
                            else 180}
                    got = {}
                    for k, v in want.items():
                        _dfset(r, k, v)
                        got[k] = _df_cfg(r).get(k)
                    out["read_back"] = got
                    bad = {k: (want[k], got[k]) for k in want if got[k] != want[k]}
                    if bad:
                        raise Refused(f"{n}: settings not read back: {bad}")
                    s.confirm(f"{len(want)} read back")
        return True, f"the web DF settings on both: {res}", res
    except (Refused, ConnectionError, OSError, subprocess.SubprocessError) as e:
        return False, f"{type(e).__name__}: {e}" if not isinstance(e, Refused) else str(e), res
    finally:
        oa.home_both(o)


ARRAY3 = [[0, 0], [30, 0], [15, 26]]


def t_web_df_layouts(o):
    """On each radio, page I on the test source: the Custom layout editor's Save and use (POST /api/df/array) refuses
    one antenna, two in the same place and one 20 m out; takes three: /mnt/df_array.txt with three ANT lines, the layout
    CUSTOM (kind 9) and 'CUSTOM 3 ANT' on page I, GET /api/df/array the same three; Use on each layout of the table
    (kind and its size, as the page sends them) read back, UCA-4 named on page I. File and layout as found after"""
    res = {}
    try:
        for n, r in _both(o):
            out = res[n] = {}
            with _df_on(o, n):
                with o.step(f"{n}: bad custom arrays refused") as s:
                    got = {}
                    for label, xy, word in (("one", [[10, 0]], "Two to five antennas"),
                                            ("same place", [[0, 0], [0, 0.4]], "same place"),
                                            ("20 m", [[0, 0], [2500, 0]], "under 20 m")):
                        st, ans = _web(r, "/api/df/array", "POST", {"xy": xy})
                        got[label] = (st, word in _msg(ans))
                    out["bad"] = got
                    if any(st != 400 or not said for st, said in got.values()):
                        raise Refused(f"{n}: bad arrays answered {got}")
                    s.confirm(f"{got}")
                with o.step(f"{n}: three antennas saved and used: the file, CUSTOM on page I") as s:
                    st, ans = _web(r, "/api/df/array", "POST", {"xy": ARRAY3})
                    if st != 200:
                        raise Refused(f"{n}: Save and use: {st} {_msg(ans)}")
                    lines = [x for x in oa.ssh(r, "cat /mnt/df_array.txt").splitlines() if "# ANT" in x]
                    kind = _until_true(f"{n}: CUSTOM in use", lambda: _df_cfg(r).get("kind") == 9, 6, 0.5)
                    st, xy = _web(r, "/api/df/array")
                    time.sleep(1.5)
                    txt = _page_i_text(o, r, "page I custom")
                    out.update(lines=len(lines), kind=kind, xy=xy.get("xy") if isinstance(xy, dict) else xy,
                               shown=bool(re.search(r"CUSTOM\s*3\s*ANT", txt)))
                    if len(lines) != 3 or not out["shown"] or out["xy"] != ARRAY3:
                        raise Refused(f"{n}: custom: {len(lines)} ANT lines, xy {out['xy']}, page I CUSTOM 3 ANT "
                                      f"{out['shown']}")
                    s.confirm("three ANT lines, CUSTOM 3 ANT")
                with o.step(f"{n}: Use on each layout of the table; UCA-4 on page I") as s:
                    d = _dfj(r)
                    lays = d.get("arr", {}).get("layouts", [])
                    used, uca4 = {}, None
                    for i, row in enumerate(lays):
                        _dfset(r, "kind", i)
                        _dfset(r, "size_mm", int(round(row[4])))
                        c = _df_cfg(r)
                        used[row[0]] = c.get("kind") == i
                        if row[0] == "UCA-4":
                            time.sleep(1.5)
                            uca4 = "UCA-4" in _page_i_text(o, r, "page I UCA-4").replace("O", "0").replace(
                                "UCA-A", "UCA-4")
                    out.update(layouts=used, uca4=uca4)
                    if not lays or not all(used.values()) or not uca4:
                        raise Refused(f"{n}: layouts used {used}, UCA-4 on page I {uca4}")
                    s.confirm(f"{len(lays)} layouts, UCA-4 shown")
        return True, f"the web DF layouts on both: {res}", res
    except (Refused, ConnectionError, OSError, subprocess.SubprocessError) as e:
        return False, f"{type(e).__name__}: {e}" if not isinstance(e, Refused) else str(e), res
    finally:
        oa.home_both(o)


DF_LOG_HEAD = ("utc,freq_hz,bearing_ant0,heading,heading_from,bearing,plus_minus,fit_pct,level_db,snr_db,method,"
               "sources,other_bearings,lat,lon,target")


def t_web_df_bearing_log(o):
    """On each radio, page I on the test source: the Bearing log on for 12 s writes /mnt/df_log/<UTC day>.csv with the
    header's sixteen columns, rows over the squelch (the test carrier's), at most two a second for the target, each
    row sixteen fields, utc as YYYY-MM-DDTHH:MM:SS.mmmZ; the web Files page lists it. Off again; the file as found
    (positions in it never said)"""
    res = {}
    try:
        for n, r in _both(o):
            out = res[n] = {}
            day = oa.ssh(r, "date -u +%Y-%m-%d").strip()
            path = f"/mnt/df_log/{day}.csv"
            had_dir = bool(oa.ssh(r, "[ -d /mnt/df_log ] && echo y; true").strip())
            with _df_on(o, n), oa.file_kept(r, path):
                with o.step(f"{n}: the Bearing log on 12 s: its CSV") as s:
                    n0 = int(oa.ssh(r, f"cat {path} 2>/dev/null | wc -l").strip() or 0)
                    _dfset(r, "log", 1)
                    t0 = time.time()
                    time.sleep(12)
                    _dfset(r, "log", 0)
                    dt = time.time() - t0
                    text = oa.ssh(r, f"cat {path} 2>/dev/null; true", 30)
                    rows = list(csv.reader(io.StringIO(text)))
                    head = ",".join(rows[0]) if rows else ""
                    new = rows[max(1, n0):]
                    main = [x for x in new if x and x[-1] == "1"]
                    out.update(header=head == DF_LOG_HEAD, rows=len(new), main_per_s=round(len(main) / dt, 2),
                               fields=sorted({len(x) for x in new}),
                               utc=all(re.fullmatch(r"\d{4}-\d\d-\d\dT\d\d:\d\d:\d\d\.\d{3}Z", x[0]) for x in new))
                    bad = []
                    if not out["header"]:
                        bad.append(f"header {head[:60]!r}")
                    if len(new) < 3:
                        bad.append(f"{len(new)} rows")
                    if out["main_per_s"] > 2.2 or out["fields"] != [16] or not out["utc"]:
                        bad.append(f"{out['main_per_s']} a second, fields {out['fields']}, utc {out['utc']}")
                    if bad:
                        raise Refused(f"{n}: the bearing log: {bad}")
                    s.confirm(f"{len(new)} rows, {out['main_per_s']}/s for the target")
                with o.step(f"{n}: the Files page lists it") as s:
                    st, page = _web(r, "/files/df_log/")
                    out["files"] = st == 200 and f"{day}.csv" in str(page)
                    if not out["files"]:
                        st2, page2 = _web(r, "/files/")
                        if not (st2 == 200 and "df_log" in str(page2)):
                            raise Refused(f"{n}: the Files page: /files/df_log/ {st}, /files/ {st2}")
                    s.confirm("listed")
            if not had_dir:
                oa.ssh(r, "rmdir /mnt/df_log 2>/dev/null; true")
        return True, f"the bearing log on both: {res}", res
    except (Refused, ConnectionError, OSError, subprocess.SubprocessError) as e:
        return False, f"{type(e).__name__}: {e}" if not isinstance(e, Refused) else str(e), res
    finally:
        oa.home_both(o)


def t_web_df_start_letgo(o):
    """On each radio with page I closed (the Sentry's A) and the test source: 'Start direction finding' from the web
    (POST /api/df/run on) starts x6x00-df; the page's polls of /api/df (every 2 s here) keep it running 30 s; with no
    browser left it goes about 20 s after the last one (not before 12 s, gone by 40 s); started again, 'Let the Kraken
    go' (run off) ends it at once (within 8 s)"""
    res = {}
    try:
        for n, r in _both(o):
            out = res[n] = {}
            with _df_on(o, n, page=False):
                bench.open_page(r, "A")
                _until_true(f"{n}: no x6x00-df before", lambda: not _df_pid(r), 40, 1.0)
                with o.step(f"{n}: Start direction finding: x6x00-df; kept 30 s by the page's polls") as s:
                    st, ans = _web(r, "/api/df/run", "POST", {"on": 1})
                    if st != 200:
                        raise Refused(f"{n}: Start: {st} {_msg(ans)}")
                    _until_true(f"{n}: x6x00-df started", lambda: _df_pid(r), 12, 0.5)
                    end = time.time() + 30
                    while time.time() < end:
                        _web(r, "/api/df")
                        time.sleep(2.0)
                    out["kept"] = bool(_df_pid(r))
                    if not out["kept"]:
                        raise Refused(f"{n}: x6x00-df ended while the page polled")
                    s.confirm("running 30 s under the polls")
                with o.step(f"{n}: the last browser gone: released about 20 s later") as s:
                    t0 = time.time()
                    while time.time() - t0 < 45 and _df_pid(r):
                        time.sleep(1.0)
                    gone_s = round(time.time() - t0, 1)
                    out["released_s"] = gone_s
                    if _df_pid(r) or gone_s < 12 or gone_s > 40:
                        raise Refused(f"{n}: released {gone_s} s after the last poll (about 20 wanted)")
                    s.confirm(f"released after {gone_s} s")
                with o.step(f"{n}: started again, 'Let the Kraken go': ended at once") as s:
                    _web(r, "/api/df/run", "POST", {"on": 1})
                    _until_true(f"{n}: x6x00-df started", lambda: _df_pid(r), 12, 0.5)
                    # pressed as the page shows it running (/api/df connected: the GUI's link to the daemon up), as
                    # someone at /df would: the first run let it go the moment its process was there, before the link
                    # (11-28: the X6200's ended past 8 s); the page polls meanwhile, as it does
                    _until_true(f"{n}: the daemon's link up", lambda: _dfj(r).get("connected"), 12, 0.5)
                    time.sleep(1.0)
                    t0 = time.time()
                    st, ans = _web(r, "/api/df/run", "POST", {"on": 0})
                    if st != 200:
                        raise Refused(f"{n}: Let the Kraken go: {st} {_msg(ans)}")
                    while time.time() - t0 < 25 and _df_pid(r):     # past the 8 s: how long it took is the finding
                        time.sleep(0.3)
                    out["let_go_s"] = round(time.time() - t0, 1)
                    if _df_pid(r):
                        raise Refused(f"{n}: x6x00-df still running 25 s after 'Let the Kraken go'")
                    if out["let_go_s"] > 8:
                        raise Refused(f"{n}: x6x00-df ended {out['let_go_s']} s after 'Let the Kraken go', not at once "
                                      f"(within 8 s; about 15 s is the daemon's own end with no client, the GUI's Q "
                                      f"not taken: /tmp/x6x00-df.log 'no client for 15 s')")
                    s.confirm(f"ended in {out['let_go_s']} s")
        return True, f"the web DF page started and let the Kraken go on both: {res}", res
    except (Refused, ConnectionError, OSError, subprocess.SubprocessError) as e:
        return False, f"{type(e).__name__}: {e}" if not isinstance(e, Refused) else str(e), res
    finally:
        oa.home_both(o)


def t_web_df_gps(o):
    """With the Bluetooth GPS connected and a fix: on each radio (page I on the test source) the web DF page's GPS block
    (/api/df gp) has gpsd and a 2D/3D fix, its position within 100 m of gpspipe's, speed and heading fields; the
    Bluetooth GPS choice (/api/btgps) connected and listing the GLO 2. Positions compared here, never said"""
    H.owner_gate("gps", "the Bluetooth GPS on with a fix")
    res = {}
    try:
        for n, r in _both(o):
            out = res[n] = {}
            with _df_on(o, n):
                with o.step(f"{n}: the GPS block against gpspipe; the Bluetooth GPS choice") as s:
                    gp = _until_true(f"{n}: the GPS block with a fix", lambda: (lambda g: g if g and g.get("gpsd") and
                                     (g.get("mode") or 0) >= 2 else None)(_dfj(r).get("gp")), 20, 1.0)
                    tpv = oa.ssh(r, "gpspipe -w -n 15 2>/dev/null | grep -m1 '\"class\":\"TPV\".*\"lat\"'; true", 30)
                    t = json.loads(tpv) if tpv.strip() else {}
                    dist = None
                    if "lat" in t and gp.get("lat") is not None:
                        dist = 6371000 * math.radians(math.hypot(t["lat"] - gp["lat"], (t["lon"] - gp["lon"]) *
                                                                 math.cos(math.radians(t["lat"]))))
                    st, bt = _web(r, "/api/btgps")
                    names = [p.get("name", "") for p in (bt.get("paired") or [])] if isinstance(bt, dict) else []
                    out.update(mode=gp.get("mode"), within_m=round(dist) if dist is not None else None,
                               speed="speed" in gp, heading="heading" in gp,
                               bt_state=bt.get("state") if isinstance(bt, dict) else None,
                               glo=any("GLO" in x.upper() for x in names))
                    if dist is None or dist > 100 or not out["speed"] or not out["heading"]:
                        raise Refused(f"{n}: the GPS block: {out}")
                    if out["bt_state"] != "connected" or not out["glo"]:
                        raise Refused(f"{n}: the Bluetooth GPS choice: {out['bt_state']}, GLO listed {out['glo']}")
                    s.confirm(f"fix {gp.get('mode')}D within {out['within_m']} m; GLO connected")
        return True, f"the web DF page's GPS block on both: {res}", res
    except (Refused, ValueError) as e:
        return False, str(e), res
    finally:
        oa.home_both(o)


# ==== The web pages in headless Chromium ====

OBS_JS = r"""() => {
  window.__rst = []; window.__rstLast = {};
  const rec = () => document.querySelectorAll('#messages tbody tr[data-key]').forEach(tr => {
    const s = tr.querySelector('span.rst'), t = s ? s.textContent.trim() : '', k = tr.dataset.key;
    if (window.__rstLast[k] !== t) { window.__rstLast[k] = t; window.__rst.push([k, t]); } });
  new MutationObserver(rec).observe(document.body, {subtree: true, childList: true, characterData: true,
                                                    attributes: true});
  rec();
}"""
EFFECT_PAGES = ("/cw_messages", "/memories", "/macros", "/bands", "/digital_modes")


def _cw_msgs(r):
    st, d = _web(r, "/api/cw_messages")
    if st != 200 or not isinstance(d, dict):
        raise Refused(f"{r.name}: GET /api/cw_messages {st}")
    return d.get("messages", [])


def _rst(page, key):
    return _text(page, f"#messages tbody tr[data-key='{key}'] span.rst")


def t_web_rows(o):
    """On each radio's web CW messages page (headless): a row edited says Unsaved and the bar counts it with Save all
    and Discard; Save goes Saving... then Saved, the radio's list has the text; the same row edited again while the
    radio's side changed it (another client's PUT), another row saved: the first says 'Changed on the radio
    meanwhile' with Reload, the bar counts it; leaving with a row unsaved asks first (beforeunload); the list pages
    (CW messages, memories, macros, bands, digital modes) say 'Takes effect'. The messages put back as found"""
    res = {}
    try:
        for n, r in _both(o):
            out = res[n] = {}
            msgs0 = _cw_msgs(r)
            added = []
            try:
                while len(_cw_msgs(r)) < 2:
                    before = {m["id"] for m in _cw_msgs(r)}
                    st, d = _web(r, "/api/cw_messages", "POST", {"text": "Q9TST BENCH ROW"})
                    if st != 200:
                        raise Refused(f"{n}: a row not added: {st} {_msg(d)}")
                    added += [m["id"] for m in d.get("messages", []) if m["id"] not in before]
                msgs = _cw_msgs(r)
                ka, kb = str(msgs[0]["id"]), str(msgs[1]["id"])
                ta, tb = msgs[0]["text"], msgs[1]["text"]
                with _page(r, "/cw_messages", token=False, mic=False) as (page, ctx):
                    page.evaluate(OBS_JS)
                    A, B = f"#messages tbody tr[data-key='{ka}']", f"#messages tbody tr[data-key='{kb}']"
                    with o.step(f"{n}: a row edited: Unsaved, the bar with Save all and Discard") as s:
                        page.fill(f"{A} input.name", (ta + " Q9")[:64])
                        _wait_page(page, "Unsaved", f"document.querySelector(\"{A} span.rst\") && "
                                   f"document.querySelector(\"{A} span.rst\").textContent.trim() == 'Unsaved'", 4)
                        bar = _text(page, ".dp-tools")
                        out["bar"] = bar
                        if "1 unsaved" not in bar or "Save all" not in bar or "Discard" not in bar:
                            raise Refused(f"{n}: the bar reads {bar!r}")
                        s.confirm(bar)
                    with o.step(f"{n}: Save: Saving... then Saved; the radio has it") as s:
                        page.click(f"{A} button.action.save")
                        _wait_page(page, "Saved", f"['Saved', 'Applied on the radio'].includes("
                                   f"(document.querySelector(\"{A} span.rst\") || {{}}).textContent?.trim())", 8)
                        seen = [t for k, t in page.evaluate("window.__rst") if k == ka]
                        now = next((m["text"] for m in _cw_msgs(r) if str(m["id"]) == ka), None)
                        out.update(states=seen, saved=now == (ta + " Q9")[:64])
                        if "Saving..." not in seen or not out["saved"]:
                            raise Refused(f"{n}: Save went {seen}; the radio has {now!r}")
                        s.confirm(" -> ".join(seen))
                    with o.step(f"{n}: changed on the radio meanwhile: Changed on the radio, the bar with Reload") \
                            as s:
                        page.fill(f"{A} input.name", (ta + " Q8")[:64])
                        st, d = _web(r, f"/api/cw_messages/{ka}", "PUT", {"text": (ta + " Q7")[:64]})
                        if st != 200:
                            raise Refused(f"{n}: the other client's change: {st} {_msg(d)}")
                        page.fill(f"{B} input.name", (tb + " Q9")[:64])
                        page.click(f"{B} button.action.save")
                        _wait_page(page, "Changed on the radio", f"(document.querySelector(\"{A} span.rst\") || {{}})"
                                   f".textContent?.trim().startsWith('Changed on the radio')", 8)
                        # the row says it, its Reload in its own state (edit_flow.js rebuild: 'Changed on the radio
                        # meanwhile: Save keeps yours, [Reload]'); the bar only counts it as held ('1 unsaved · Save
                        # all · Discard', tools()): the first run looked for the row's words in the bar (11-28)
                        row = _rst(page, ka)
                        bar = _text(page, ".dp-tools")
                        out.update(changed_row=row, changed_bar=bar)
                        if "Changed on the radio meanwhile" not in row or "Reload" not in row:
                            raise Refused(f"{n}: the row after a change meanwhile: {row!r}")
                        if "1 unsaved" not in bar or "Save all" not in bar:
                            raise Refused(f"{n}: the bar does not count the changed row: {bar!r}")
                        s.confirm(f"{row}; {bar}")
                    with o.step(f"{n}: leaving with a row unsaved asks first") as s:
                        # sync Playwright hands events over only inside its own calls: the dialog waited for by one
                        # (expect_event); a handler and time.sleep never saw it (2026-11-29, '[]' on a page that asks)
                        kinds = []
                        try:
                            with page.expect_event("dialog", timeout=6000) as ev:
                                page.close(run_before_unload=True)
                            kinds.append(ev.value.type)
                            try:
                                ev.value.accept()
                            except Exception:
                                pass
                        except Exception as e:
                            if "Timeout" not in type(e).__name__ and "imeout" not in str(e):
                                raise
                        out["leave"] = kinds
                        if "beforeunload" not in kinds:
                            raise Refused(f"{n}: leaving with unsaved rows asked nothing ({kinds})")
                        s.confirm("asked")
                with o.step(f"{n}: the list pages say 'Takes effect'") as s:
                    lacking = []
                    with _page(r, EFFECT_PAGES[0], token=False, mic=False) as (page, ctx):
                        for path in EFFECT_PAGES:
                            page.goto(f"http://{r.host}{path}", wait_until="domcontentloaded", timeout=25000)
                            time.sleep(2.0)
                            if not page.evaluate("document.body.innerText.includes('Takes effect')"):
                                lacking.append(path)
                    out["effect_missing"] = lacking
                    if lacking:
                        raise Refused(f"{n}: no 'Takes effect' on {lacking}")
                    s.confirm(f"{len(EFFECT_PAGES)} pages")
            finally:
                for m in msgs0:
                    _web(r, f"/api/cw_messages/{m['id']}", "PUT", {"text": m["text"]})
                for i in sorted(added, reverse=True):
                    _web(r, f"/api/cw_messages/{i}", "DELETE")
                if [m["text"] for m in _cw_msgs(r)] != [m["text"] for m in msgs0]:
                    o.st.ev(f"{n}: the CW messages not as found after the rows test", "bad")
        return True, f"the web rows' save states on both: {res}", res
    except Refused as e:
        return False, str(e), res
    except Exception as e:  # noqa: BLE001  (the browser's own errors)
        return False, f"{type(e).__name__}: {e}", res
    finally:
        oa.home_both(o)


FLEX_JS = "getComputedStyle(document.getElementById('pn')).flexDirection"


def t_panel_options(o):
    """On each radio's Panel (headless, its own browser): landscape at 1280x800 (the panel in a row); Light theme
    (#pn data-theme light), the colours (Waterfall: fire), Fullscreen (#pn full screen, then left), App mode (body
    .app); after a reload theme, colours and App mode kept (localStorage); portrait at 600x900 (a column)"""
    res = {}
    try:
        for n, r in _both(o):
            out = res[n] = {}
            with o.step(f"{n}: the Panel's own options set, kept after a reload; landscape and portrait") as s:
                with _page(r, "/panel", viewport={"width": 1280, "height": 800}) as (page, ctx):
                    out["landscape"] = page.evaluate(FLEX_JS)
                    page.click("#theme")
                    page.click("#pal")
                    out["status"] = _text(page, "#st")
                    try:
                        page.click("#full")
                        time.sleep(1.0)
                        out["fullscreen"] = page.evaluate("document.fullscreenElement ? document.fullscreenElement.id "
                                                          ": ''")
                        page.evaluate("document.fullscreenElement && document.exitFullscreen()")
                    except Exception as e:  # noqa: BLE001
                        out["fullscreen"] = f"not taken: {e}"[:80]
                    page.click("#appmode")
                    page.reload(wait_until="domcontentloaded")
                    time.sleep(3)
                    out.update(theme=page.evaluate("document.getElementById('pn').dataset.theme || ''"),
                               app=page.evaluate("document.body.classList.contains('app')"),
                               palette=page.evaluate("(JSON.parse(localStorage.getItem('x6100panel') || '{}'))"
                                                     ".palette || ''"))
                    page.set_viewport_size({"width": 600, "height": 900})
                    time.sleep(1.0)
                    out["portrait"] = page.evaluate(FLEX_JS)
                bad = []
                if out["landscape"] != "row" or out["portrait"] != "column":
                    bad.append(f"layout {out['landscape']} / {out['portrait']}")
                if out["theme"] != "light" or not out["app"] or out["palette"] != "fire":
                    bad.append(f"after the reload theme {out['theme']!r}, app {out['app']}, colours {out['palette']!r}")
                if "fire" not in out["status"].lower():
                    bad.append(f"the colours' status {out['status']!r}")
                if out["fullscreen"] != "pn":
                    bad.append(f"fullscreen {out['fullscreen']!r}")
                if bad:
                    raise Refused(f"{n}: {bad}")
                s.confirm(f"{out}")
        return True, f"the Panel's own options on both: {res}", res
    except Refused as e:
        return False, str(e), res
    except Exception as e:  # noqa: BLE001
        return False, f"{type(e).__name__}: {e}", res


SWALLOW = r"^(set|key|knob) |^trx:"


def t_panel_keys(o):
    """On each radio's Panel (headless, the bench's session, in control; what the keys would do to the radio
    recorded and not sent): ArrowRight sends 'set freq' one step up, Shift ten steps; ']' 'set vol' one up; Space on the
    page presses and lets go the PTT ('key PTT 1 N', 'key PTT 0'); Space in the Log tab's call field types a space and
    sends no PTT, nor on a button reached by Tab"""
    res = {}
    try:
        for n, r in _both(o):
            out = res[n] = {}
            with o.step(f"{n}: the Panel's keys and what they send") as s:
                # the Log's QSO swallowed too: a Tab-reached LOG button must log nothing
                with _page(r, "/panel", kind="tx", drop=r"^(set|key|knob|logq\??) |^trx:") as (page, ctx):
                    _in_control(page)
                    f, step, vol = int(r.state.get("freq", 0)), int(r.state.get("step") or 0), int(
                        r.state.get("vol") or 0)
                    page.evaluate("document.activeElement && document.activeElement.blur()")
                    t0 = _now(page)
                    page.keyboard.press("ArrowRight")
                    time.sleep(0.6)
                    s1 = _sent(page, t0, r"^set freq ")
                    t1 = _now(page)
                    page.keyboard.press("Shift+ArrowRight")
                    time.sleep(0.6)
                    s2 = _sent(page, t1, r"^set freq ")
                    t2 = _now(page)
                    page.keyboard.press("]")
                    time.sleep(0.5)
                    s3 = _sent(page, t2, r"^set vol ")
                    t3 = _now(page)
                    page.keyboard.down("Space")
                    time.sleep(0.6)
                    page.keyboard.up("Space")
                    time.sleep(0.5)
                    s4 = _sent(page, t3, r"^key PTT")
                    page.click('.tabs button[data-tab="log"]')
                    page.fill("#lg-call", "Q9")
                    page.focus("#lg-call")
                    t4 = _now(page)
                    page.keyboard.press("Space")
                    time.sleep(0.5)
                    s5 = _sent(page, t4, r"^key PTT")
                    val = page.input_value("#lg-call")
                    page.fill("#lg-call", "")
                    page.evaluate("document.activeElement && document.activeElement.blur()")
                    tag = ""
                    for _ in range(40):
                        page.keyboard.press("Tab")
                        tag = page.evaluate("document.activeElement ? document.activeElement.tagName : ''")
                        if tag == "BUTTON" and page.evaluate("document.activeElement.id") not in ("pttbtn", "lg-log"):
                            break
                    t5 = _now(page)
                    page.keyboard.press("Space")
                    time.sleep(0.5)
                    s6 = _sent(page, t5, r"^key PTT")
                    page.fill("#lg-call", "")
                up = [int(x.split()[2]) - f for x in s1]
                ten = [int(x.split()[2]) - f for x in s2]
                out.update(step=step, up=up, ten=ten, vol=s3, space=s4, field=(val, s5), tab_button=(tag, s6))
                bad = []
                if up != [step]:
                    bad.append(f"ArrowRight sent {s1} (step {step})")
                if not ten or ten[-1] not in (10 * step, 11 * step):
                    bad.append(f"Shift+ArrowRight sent {s2}")
                if s3 != [f"set vol {vol + 1}"]:
                    bad.append(f"']' sent {s3} (volume {vol})")
                if not any(x.startswith("key PTT 1 ") for x in s4) or "key PTT 0" not in s4:
                    bad.append(f"Space on the page sent {s4}")
                if s5 or val != "Q9 ":
                    bad.append(f"Space in the call field: {val!r}, sent {s5}")
                if tag != "BUTTON" or s6:
                    bad.append(f"Space on a Tab-reached {tag}: sent {s6}")
                if bad:
                    raise Refused(f"{n}: {bad}")
                s.confirm(f"step {step}: {up}, {ten}; vol {s3}; PTT {len(s4)} texts; field and button none")
            r.take_control()
        return True, f"the Panel's keyboard on both: {res}", res
    except Refused as e:
        return False, str(e), res
    except Exception as e:  # noqa: BLE001
        return False, f"{type(e).__name__}: {e}", res
    finally:
        oa.home_both(o)


def t_panel_mic(o):
    """On each radio's Panel over https (headless, the bench's session, in control, the transmitter locked on the
    Sentry's A, a PTT that would reach the radio swallowed): Mic on with the microphone never granted (its request
    left unanswered): a PTT press says 'No TX' and 'Microphone not ready', sends no 'key PTT' and no TCI 'trx'; the
    radio stays off the air"""
    res = {}
    try:
        for n, r in _both(o):
            out = res[n] = {}
            with o.step(f"{n}: Mic on, not granted: the PTT says No TX and sends nothing") as s:
                bench.open_page(r, "A")
                if r.state.get("rxo") != 1:
                    bench.arm(r, False)
                with _page(r, "/panel", kind="tx", https=True, drop=r"^key |^trx:", extra_js=[NO_MIC_JS]) as (page,
                                                                                                           ctx):
                    _in_control(page)
                    page.click("#mic")
                    time.sleep(1.5)
                    pressed = page.get_attribute("#mic", "aria-pressed")
                    btn = page.locator("#pttbtn")
                    btn.scroll_into_view_if_needed()
                    bb = btn.bounding_box()
                    t0, texts, keyed = _now(page), [], False
                    page.mouse.move(bb["x"] + bb["width"] / 2, bb["y"] + bb["height"] / 2)
                    page.mouse.down()
                    end = time.time() + 1.5
                    while time.time() < end:
                        texts.append(_text(page, "#pttbtn"))
                        keyed = keyed or bool(r.tx)
                        time.sleep(0.1)
                    page.mouse.up()
                    time.sleep(0.5)
                    sent = _sent(page, t0, r"^key PTT 1|^trx:\d+,true")
                    st = _text(page, "#st")
                out.update(mic=pressed, ptt=sorted(set(t for t in texts if t)), sent=sent, keyed=keyed, status=st)
                if keyed:
                    raise Refused(f"{n} WENT ON THE AIR")
                if pressed != "true":
                    raise Refused(f"{n}: Mic did not stay on while asking (aria-pressed {pressed!r})")
                if sent or not any("No TX" in t for t in texts) or "Microphone not ready" not in (st + " ".join(texts)):
                    raise Refused(f"{n}: the press: {out['ptt']}, status {st!r}, sent {sent}")
                s.confirm(f"No TX, nothing sent ({st[:60]!r})")
            r.take_control()
        return True, f"the browser's mic not ready refused the PTT on both: {res}", res
    except Refused as e:
        return False, str(e), res
    except Exception as e:  # noqa: BLE001
        return False, f"{type(e).__name__}: {e}", res
    finally:
        oa.home_both(o)


def _chip_js(word, cls):
    return (f"(() => {{ const c = [...document.querySelectorAll('#hl span.hc')].find(s => "
            f"s.innerText.trim().startsWith({json.dumps(word)})); return c && c.classList.contains({json.dumps(cls)}) "
            f"? c.innerText.trim() : ''; }})()")


def _close_ws(page):
    page.evaluate("window.__ws.forEach(w => { try { w.close(); } catch (e) {} })")


def t_link_bar(o):
    """On each radio's Panel (headless): the bar's Link and Spectrum green, Access operate, a Control chip; the page's
    pings unanswered (a stalled link): Link amber ('Link silent N s'), the radio's controls greyed (.pn-radio.stale),
    'The radio does not answer. What is shown is from N s ago'; the link gone and the radio out of reach: Link red;
    reachable again: green"""
    res = {}
    try:
        for n, r in _both(o):
            out = res[n] = {}
            with _page(r, "/panel") as (page, ctx):
                with o.step(f"{n}: the bar green") as s:
                    _wait_page(page, "Link green", _chip_js("Link", "ok"), 15)
                    time.sleep(2.0)
                    ch = _chips(page)
                    out["start"] = {k: v[0] for k, v in ch.items()}
                    if ch.get("Spectrum", ("",))[0] != "ok" or "operate" not in ch.get("Access", ("", ""))[1] or \
                            "Control" not in ch:
                        raise Refused(f"{n}: the bar at the start: {ch}")
                    s.confirm(f"{out['start']}")
                with o.step(f"{n}: pings unanswered: Link amber, controls grey, 'what is shown is from N s ago'") as s:
                    page.evaluate("window.__drop.ping = true")
                    amber = _wait_page(page, "Link amber", _chip_js("Link", "stale"), 25)
                    grey = page.evaluate("!!document.querySelector('.pn-radio.stale')")
                    msg = _text(page, "#msg")
                    out.update(amber=amber, grey=grey, msg=msg[:120])
                    if not grey or "The radio does not answer" not in msg or not re.search(
                            r"What is shown is from \d+ (s|min|h) ago|Nothing from the radio yet", msg):
                        raise Refused(f"{n}: stalled: grey {grey}, {msg[:120]!r}")
                    s.confirm(f"{amber}; {msg[:60]!r}")
                with o.step(f"{n}: the link gone, the radio out of reach: Link red; reachable: green") as s:
                    page.route("**/api/remote", lambda route: route.abort())
                    _close_ws(page)
                    red = _wait_page(page, "Link red", _chip_js("Link", "off"), 20)
                    page.unroute("**/api/remote")
                    page.evaluate("window.__drop.ping = false")
                    green = _wait_page(page, "Link green again", _chip_js("Link", "ok"), 45)
                    out.update(red=red, green=green)
                    s.confirm(f"{red} -> {green}")
        return True, f"the link bar on both: {res}", res
    except Refused as e:
        return False, str(e), res
    except Exception as e:  # noqa: BLE001
        return False, f"{type(e).__name__}: {e}", res


def _countdowns(page, secs):
    """The 'Trying again in N s' countdowns' starting values seen in #msg over secs"""
    starts, last = [], None
    end = time.time() + secs
    while time.time() < end:
        m = re.search(r"Trying again in (\d+) s", _text(page, "#msg"))
        v = int(m.group(1)) if m else None
        if v is not None and (last is None or v > last):
            starts.append(v)
        last = v if v is not None else last
        time.sleep(0.2)
    return starts


def t_link_reconnect(o):
    """On each radio's Panel (headless): the browser remote switched off on the radio (POST /api/remote): the page says
    'The browser remote is off on the radio' with Turn it on, which turns it on and the page reconnects; the radio's
    socket unreachable: 'Trying again in N s' after 1, 2, 4, 8 then 15 s, Try now trying at once; an update under way
    (/api/update's job): 'The radio is installing an update'; the radio out of reach: 'The radio is not reachable';
    reachable: connected again; the GUI restarted (planned): 'The radio restarted'. /mnt/remote.conf as found"""
    import orch_cable as oc
    res = {}
    try:
        for n, r in _both(o):
            out = res[n] = {}
            with oa.file_kept(r, "/mnt/remote.conf"), _page(r, "/panel") as (page, ctx):
                _wait_page(page, "Link green", _chip_js("Link", "ok"), 15)
                with _silent(o, [n], "the browser remote off and on (the reconnect test)"):
                    with o.step(f"{n}: the remote off on the radio: the page says so; Turn it on: back") as s:
                        st, ans = _web(r, "/api/remote", "POST", {"enabled": False})
                        if st != 200:
                            raise Refused(f"{n}: the remote not switched off: {st} {_msg(ans)}")
                        _wait_page(page, "remote off", "(document.querySelector('#msg') || {}).innerText?.includes("
                                   "'The browser remote is off on the radio')", 30)
                        page.locator("#msg button.primary", has_text="Turn it on").click()
                        _wait_page(page, "Link green again", _chip_js("Link", "ok"), 45)
                        st, d = _web(r, "/api/remote")
                        out["on_again"] = isinstance(d, dict) and d.get("enabled") is True
                        if not out["on_again"]:
                            raise Refused(f"{n}: Turn it on left the remote {_short(d, 80)}")
                        s.confirm("off said, Turn it on reconnected")
                    oc._reconnect(o, n, "the remote on again")
                    r.take_control()
                with o.step(f"{n}: the socket unreachable: tries after 1, 2, 4, 8, 15 s; Try now at once") as s:
                    fake = json.dumps({"enabled": True, "port": 9, "tci_port": 50001, "tci_enabled": True})
                    asks = []
                    page.on("request", lambda q: asks.append(time.time()) if "/api/remote" in q.url else None)
                    page.route("**/api/remote", lambda route: route.fulfill(status=200, content_type="application/json",
                                                                            body=fake))
                    _close_ws(page)
                    starts = _countdowns(page, 40)
                    k0 = len(asks)
                    t0 = time.time()
                    page.locator("#msg button.primary", has_text="Try now").click()
                    time.sleep(1.5)
                    at_once = any(t >= t0 for t in asks[k0:])
                    out.update(backoff=starts[:7], try_now=at_once)
                    want = [1, 2, 4, 8, 15]
                    seq = [x for x in starts if x in want]
                    if not any(seq[i:i + 4] == [2, 4, 8, 15] for i in range(len(seq))) or not at_once:
                        raise Refused(f"{n}: the countdowns {starts[:8]} (1, 2, 4, 8, 15 wanted), Try now at once "
                                      f"{at_once}")
                    s.confirm(f"{starts[:6]}; Try now at once")
                with o.step(f"{n}: an update under way said; out of reach said; reachable: connected") as s:
                    page.route("**/api/update", lambda route: route.fulfill(
                        status=200, content_type="application/json",
                        body=json.dumps({"running": "bench", "job": {"running": True, "what": "bench"}})))
                    upd = _wait_page(page, "the update said", "(document.querySelector('#msg') || {}).innerText?."
                                     "includes('installing an update')", 40)
                    page.unroute("**/api/update")
                    page.unroute("**/api/remote")
                    page.route("**/api/remote", lambda route: route.abort())
                    gone = _wait_page(page, "out of reach said", "(document.querySelector('#msg') || {}).innerText?."
                                      "includes('The radio is not reachable')", 40)
                    page.unroute("**/api/remote")
                    _wait_page(page, "connected again", _chip_js("Link", "ok"), 45)
                    out.update(update=bool(upd), unreachable=bool(gone))
                    s.confirm("both said; connected")
                with o.step(f"{n}: the GUI restarted: 'The radio restarted'") as s:
                    _restart(o, n, "the reconnect test's restart seen by the page")
                    said = _wait_page(page, "The radio restarted", "(document.querySelector('#st') || {}).innerText?."
                                      "includes('The radio restarted')", 60)
                    out["restarted"] = bool(said)
                    s.confirm("said")
        return True, f"the Panel's reconnects and their words on both: {res}", res
    except Refused as e:
        return False, str(e), res
    except Exception as e:  # noqa: BLE001
        return False, f"{type(e).__name__}: {e}", res
    finally:
        for r in o.r.values():
            st, d = _web(r, "/api/remote")
            if isinstance(d, dict) and d.get("enabled") is False:
                _web(r, "/api/remote", "POST", {"enabled": True})
        oa.home_both(o)


def _q9_count(r):
    out = oa.ssh(r, "cat /mnt/field/logs/*.adi 2>/dev/null | grep -io '<call:5>q9tst' | wc -l; true").split()
    return int(out[0]) if out else -1


def t_link_log(o):
    """On each radio's Panel (headless, Wavelog's upload and the WSJT-X UDP off for the test QSO): the Log tab's call
    typed (Q9TST) is kept with the tab through a reload; a QSO sent with the link gone says 'waiting for the
    connection'; connected again the page asks about it (logq?) and the radio, never having had it, says so ('not
    confirmed'), nothing logged twice; Send again logs it once. Taken out of the log after"""
    res = {}
    try:
        for n, r in _both(o):
            out = res[n] = {}
            with _qso_quiet(r), _page(r, "/panel#log") as (page, ctx):
                with o.step(f"{n}: the call typed, kept with the Log tab through a reload") as s:
                    if not page.evaluate("!!document.querySelector('#tab-log.cur')"):
                        page.click('.tabs button[data-tab="log"]')
                    page.fill("#lg-call", "Q9TST")
                    page.fill("#lg-name", "BENCH")
                    time.sleep(0.5)
                    page.reload(wait_until="domcontentloaded")
                    time.sleep(3)
                    out.update(kept=page.input_value("#lg-call"),
                               tab=page.evaluate("!!document.querySelector('#tab-log.cur')"))
                    if out["kept"] != "Q9TST" or not out["tab"]:
                        raise Refused(f"{n}: after a reload the call {out['kept']!r}, the Log tab {out['tab']}")
                    s.confirm("kept")
                with o.step(f"{n}: sent with the link gone: 'waiting for the connection'") as s:
                    page.route("**/api/remote", lambda route: route.abort())
                    _close_ws(page)
                    _wait_page(page, "Link red", _chip_js("Link", "off"), 20)
                    page.click("#lg-log")
                    time.sleep(1.0)
                    row = _text(page, "#lgrows li")
                    out["waiting"] = row
                    if "waiting for the connection" not in row and "sending" not in row:
                        raise Refused(f"{n}: the QSO's row with the link gone: {row!r}")
                    s.confirm(row[:80])
                with o.step(f"{n}: connected again: asked about (logq?), not logged twice; Send again: once") as s:
                    page.unroute("**/api/remote")
                    _wait_page(page, "connected again", _chip_js("Link", "ok"), 45)
                    _wait_page(page, "logq? asked", "window.__sent.some(x => x[2].startsWith('logq? '))", 20)
                    row2 = _wait_page(page, "the QSO settled", "(t => /logged|not confirmed|no answer|refused/.test(t) "
                                      "? t : '')(document.querySelector('#lgrows li') ? document.querySelector("
                                      "'#lgrows li').innerText : '')", 30)
                    c1 = _q9_count(r)
                    if "not confirmed" in row2:
                        page.locator("#lgrows li button.b", has_text="Send again").first.click()
                        _wait_page(page, "logged", "(document.querySelector('#lgrows li') || {}).innerText?."
                                   "includes('logged')", 15)
                    time.sleep(1.0)
                    c2 = _q9_count(r)
                    out.update(settled=row2[:80], before_send_again=c1, after=c2)
                    if c1 > 1 or c2 != 1:
                        raise Refused(f"{n}: Q9TST in the day's log {c1} after the reconnect, {c2} at the end")
                    s.confirm(f"{row2[:50]!r}; logged once")
        return True, f"the Panel's log kept through a reload and a lost link on both: {res}", res
    except Refused as e:
        return False, str(e), res
    except Exception as e:  # noqa: BLE001
        return False, f"{type(e).__name__}: {e}", res
    finally:
        oa.home_both(o)


ROWS_JS = "[...document.querySelectorAll('#ftrows > li')].map(li => li.innerText.replace(/\\s+/g, ' ').trim())"


def t_web_ft8_order(o, s, l):
    """s sends two FT8 CQs over the cable (0.1 W); l's Panel (headless) lists its decodes; the wide button ('Newest at
    the bottom' / 'Newest on top') flips the order, kept after a reload (localStorage). The distance (km or mi as
    Settings > Display's FT8/FT4 info) needs a grid, which the bench's test calls never send: not judged"""
    import orch_cable as oc
    S, L = o.r[s], o.r[l]
    res = {}
    try:
        with oc.ft8_pair(o, "web-ft8-order", senders=[s]) as watch:
            oc.role(o, s)
            with o.step(f"{s} sends two CQs, {l} decodes them") as st:
                n0 = len(L.rows)
                for k in range(2):
                    H.ft8_send(o, S, L, watch, "ft8 cq", f"web-ft8-order {k + 1}", oc.F_FT8)
                S.send("ft8 stop")
                L.wait("two decodes", lambda: len(L.rows) - n0 >= 2, 20)
                st.confirm(f"{len(L.rows) - n0} decodes")
            oc.role(o, None)
            with o.step(f"{l}'s Panel: the order flipped by the wide button, kept after a reload") as st:
                with _page(L, "/panel") as (page, ctx):
                    _wait_page(page, "two decode rows", f"{ROWS_JS}.length >= 2", 15)
                    _ft8_tab(page)
                    rows0, t0 = page.evaluate(ROWS_JS), _text(page, "#ft-order")
                    page.click("#ft-order")
                    time.sleep(0.5)
                    rows1, t1 = page.evaluate(ROWS_JS), _text(page, "#ft-order")
                    p1 = page.get_attribute("#ft-order", "aria-pressed")
                    page.reload(wait_until="domcontentloaded")
                    _wait_page(page, "rows again", f"{ROWS_JS}.length >= 2", 15)
                    _ft8_tab(page)
                    rows2, t2 = page.evaluate(ROWS_JS), _text(page, "#ft-order")
                    top = page.evaluate("(JSON.parse(localStorage.getItem('x6100panel') || '{}')).ftTop")
                res.update(rows=len(rows0), button=(t0, t1, t2), pressed=p1, ftTop=top,
                           flipped=rows1 == rows0[::-1], kept=rows2[:len(rows1)] == rows1[:len(rows2)])
                if not res["flipped"] or t0 == t1 or t2 != t1 or not top:
                    raise Refused(f"{l}: the order button {res['button']}, flipped {res['flipped']}, kept "
                                  f"{res['kept']}, ftTop {top}")
                st.confirm(f"{t0!r} -> {t1!r}, kept after the reload")
        return True, f"{l}'s Panel decode list order flipped and kept: {res}", res
    except Refused as e:
        return False, str(e), res
    except Exception as e:  # noqa: BLE001
        return False, f"{type(e).__name__}: {e}", res
    finally:
        oa.home_both(o)


def t_screen_keys(o):
    """On each radio's Screen page (headless, the bench's session, in control; what the keys would do recorded and not
    sent): F1 'key F1 1/0', ArrowRight 'knob main 1', Shift+ArrowRight 'knob main 10', ']' and '[' 'knob vol +-1',
    PageUp and PageDown 'knob mfk +-1', Enter 'key MFK 1/0', Space the PTT; with the picture list focused nothing; Enter
    on a button reached by Tab is that button's, never the MFK"""
    res = {}
    keys = [("F1", r"^key F1 [01]$", ["key F1 1", "key F1 0"]), ("ArrowRight", r"^knob main", ["knob main 1"]),
            ("Shift+ArrowRight", r"^knob main", ["knob main 10"]), ("]", r"^knob vol", ["knob vol 1"]),
            ("[", r"^knob vol", ["knob vol -1"]), ("PageUp", r"^knob mfk", ["knob mfk 1"]),
            ("PageDown", r"^knob mfk", ["knob mfk -1"]), ("Enter", r"^key MFK", ["key MFK 1", "key MFK 0"])]
    try:
        for n, r in _both(o):
            out = res[n] = {}
            with o.step(f"{n}: the Screen page's keys and what they send") as s:
                with _page(r, "/remote", kind="tx", drop=SWALLOW) as (page, ctx):
                    _in_control(page)
                    bad = []
                    for key, pat, want in keys:
                        page.evaluate("document.activeElement && document.activeElement.blur()")
                        t0 = _now(page)
                        page.keyboard.press(key)
                        time.sleep(0.5)
                        got = _sent(page, t0, pat)
                        out[key] = got
                        if got != want:
                            bad.append(f"{key}: {got}")
                    t0 = _now(page)
                    page.keyboard.down("Space")
                    time.sleep(0.6)
                    page.keyboard.up("Space")
                    time.sleep(0.4)
                    sp = _sent(page, t0, r"^key PTT")
                    if not any(x.startswith("key PTT 1 ") for x in sp) or "key PTT 0" not in sp:
                        bad.append(f"Space: {sp}")
                    page.focus("#pic")
                    t0 = _now(page)
                    page.keyboard.press("PageUp")
                    time.sleep(0.4)
                    pic = _sent(page, t0, r"^(knob|key) ")
                    page.evaluate("document.activeElement && document.activeElement.blur()")
                    tag = ""
                    for _ in range(40):
                        page.keyboard.press("Tab")
                        tag = page.evaluate("document.activeElement ? document.activeElement.tagName : ''")
                        if tag == "BUTTON" and page.evaluate("document.activeElement.id") != "pttbtn":
                            break
                    t0 = _now(page)
                    page.keyboard.press("Enter")
                    time.sleep(0.5)
                    btn = _sent(page, t0, r"^key MFK")
                    out.update(space=sp, picture_list=pic, tab_button=(tag, btn))
                    if pic:
                        bad.append(f"PageUp in the picture list sent {pic}")
                    if tag != "BUTTON" or btn:
                        bad.append(f"Enter on a Tab-reached {tag} sent {btn}")
                if bad:
                    raise Refused(f"{n}: {bad}")
                s.confirm("every key as it should, none in the list or on a button")
            r.take_control()
        return True, f"the Screen page's keyboard on both: {res}", res
    except Refused as e:
        return False, str(e), res
    except Exception as e:  # noqa: BLE001
        return False, f"{type(e).__name__}: {e}", res
    finally:
        oa.home_both(o)


AVI_NAME = "screen-20371231-235958.avi"     # newest by its name, inside the radio's 32-bit time_t


def _avi(path, frames=16, fps=8, w=320, h=240, rate=8000):
    """A small screen recording as the radio writes them (MJPEG '00dc', PCM s16 '01wb')"""
    from PIL import Image, ImageDraw

    def chunk(cc, data):
        return cc + struct.pack("<I", len(data)) + data + (b"\0" if len(data) & 1 else b"")

    def lst(kind, data):
        return chunk(b"LIST", kind + data)
    jpgs = []
    for i in range(frames):
        im = Image.new("RGB", (w, h), (20, 30 + 8 * i, 60))
        ImageDraw.Draw(im).text((10, 10), f"BENCH {i}", fill=(255, 255, 0))
        b = io.BytesIO()
        im.save(b, "JPEG", quality=70)
        jpgs.append(b.getvalue())
    per = rate // fps
    pcm = b"\0\0" * per
    mjpg = struct.unpack("<I", b"MJPG")[0]
    avih = struct.pack("<IIIIIIIIII", 1000000 // fps, 0, 0, 0x10, frames, 0, 2, 0, w, h) + b"\0" * 16
    strh_v = b"vids" + b"MJPG" + struct.pack("<IHHIIIIIIIIhhhh", 0, 0, 0, 0, 1, fps, 0, frames, 0, 0xFFFFFFFF, 0, 0, 0,
                                             w, h)
    strf_v = struct.pack("<IiiHHIIiiII", 40, w, h, 1, 24, mjpg, w * h * 3, 0, 0, 0, 0)
    strh_a = b"auds" + b"\0\0\0\0" + struct.pack("<IHHIIIIIIIIhhhh", 0, 0, 0, 0, 1, rate, 0, per * frames, 0,
                                                 0xFFFFFFFF, 2, 0, 0, 0, 0)
    strf_a = struct.pack("<HHIIHHH", 1, 1, rate, rate * 2, 2, 16, 0)
    hdrl = lst(b"hdrl", chunk(b"avih", avih) + lst(b"strl", chunk(b"strh", strh_v) + chunk(b"strf", strf_v)) +
               lst(b"strl", chunk(b"strh", strh_a) + chunk(b"strf", strf_a)))
    movi = lst(b"movi", b"".join(chunk(b"00dc", j) + chunk(b"01wb", pcm) for j in jpgs))
    body = b"AVI " + hdrl + movi
    with open(path, "wb") as f:
        f.write(b"RIFF" + struct.pack("<I", len(body)) + body)


def t_gallery(o):
    """On each radio's Gallery: a screen recording (one of its own, else a small one the test puts in /mnt/screenrec and
    takes away) converted to MP4 in the browser on the https page (the download an MP4, 'Converted NAME') where the
    browser can encode H.264; where it cannot (the bench's headless Chromium, 12-04) the card offers no Convert and
    says why. On the http page the conversion is offered only through the https link. The radio converts nothing
    itself: its ffmpeg has no encoders (the manual's 'Convert on radio' never existed, corrected 12-04)"""
    import orch_cable as oc
    res = {}
    try:
        for n, r in _both(o):
            out = res[n] = {}
            st, items = _web(r, "/api/gallery")
            recs = sorted([x for x in (items if isinstance(items, list) else []) if x.get("kind") == "screenrec"
                           and str(x.get("name", "")).endswith(".avi")], key=lambda x: x.get("size") or 0)
            made = None
            if not recs:
                local = os.path.join(oc.run_dir(o), AVI_NAME)
                _avi(local)
                oa.ssh(r, "mkdir -p /mnt/screenrec")
                subprocess.run(["scp", "-4", "-q", "-o", "BatchMode=yes", local, f"root@{r.host}:/mnt/screenrec/"
                                f"{AVI_NAME}"], check=True, timeout=60)
                made = AVI_NAME
            name = made or recs[0]["name"]
            try:
                with o.step(f"{n}: https Gallery: {name} converted to MP4 in the browser") as s:
                    with _page(r, "/gallery#screenrec", https=True, token=False, mic=False) as (page, ctx):
                        card = page.locator("#items .card.item", has_text=name)
                        _wait_page(page, "the recording's card", f"[...document.querySelectorAll('#items .card.item')]"
                                   f".some(c => c.innerText.includes({json.dumps(name)}))", 20)
                        btn = card.locator("button.primary", has_text="Convert to MP4")
                        if page.evaluate("async () => typeof h264 === 'function' && !(await h264())"):
                            # the page asks the browser once, then takes the button away: a moment to say so
                            page.wait_for_timeout(1500)
                            text = card.first.inner_text() if card.count() else ""
                            out.update(mp4="no H.264 encoder in this browser", card=text[:160])
                            if btn.count() or "cannot encode H.264" not in text:
                                raise Refused(f"{n}: no H.264 encoder in this browser, yet the https Gallery's "
                                              f"{name} reads {text[:160]!r}")
                            s.confirm("this browser cannot encode H.264: no Convert, and the card says so")
                        else:
                            if not btn.count():
                                raise Refused(f"{n}: no 'Convert to MP4' on the https Gallery's {name}")
                            try:
                                with page.expect_download(timeout=240000) as dl:
                                    btn.first.click()
                                path = dl.value.path()
                                head = open(path, "rb").read(12) if path else b""
                            except Exception:  # noqa: BLE001  (no download: the page says why)
                                head = b""
                            said = _text(page, "#status_gallery")
                            note = _text(page, "#items .card.item .note")
                            out.update(mp4=head[4:8] == b"ftyp", said=said[:80], note=note[:120])
                            if not out["mp4"]:
                                raise Refused(f"{n}: no MP4 from the browser's conversion ({said!r} {note!r})")
                            s.confirm(f"MP4; {said!r}")
                with o.step(f"{n}: the http Gallery offers the https page instead") as s:
                    with _page(r, "/gallery#screenrec", token=False, mic=False) as (page, ctx):
                        time.sleep(2.0)
                        note = page.evaluate("(e => e && !e.hidden)(document.getElementById('httpsnote'))")
                        conv = page.locator("button", has_text="Convert to MP4").count()
                    out.update(http_note=note, http_convert=conv)
                    if not note or conv:
                        raise Refused(f"{n}: http Gallery: the https note {note}, convert buttons {conv}")
                    s.confirm("the https link, no conversion here")
            finally:
                if made:
                    oa.ssh(r, f"rm -f /mnt/screenrec/{made}; true")
        return True, f"the Gallery's MP4 conversion on both, as far as this browser can: {res}", res
    except (Refused, subprocess.SubprocessError, OSError) as e:
        return False, str(e), res
    except Exception as e:  # noqa: BLE001
        return False, f"{type(e).__name__}: {e}", res


def _nm_wifi(r):
    """[(uuid, ssid)] of the radio's WiFi profiles"""
    out = []
    for ln in oa.ssh(r, "nmcli -t -f UUID,TYPE con show 2>/dev/null; true").splitlines():
        uuid, _, kind = ln.partition(":")
        if "wireless" in kind:
            out.append((uuid, oa.ssh(r, f"nmcli -g 802-11-wireless.ssid con show {uuid} 2>/dev/null; true").strip()))
    return out


def t_backup_wifi(o):
    """On each radio, the owner there (a WiFi profile rewritten under the bench's link): the Backup page's WiFi part
    downloaded and restored onto the same radio (download, upload, restore 'wifi'): 'Restored', the radio still
    reachable 10 s on, one profile per SSID, the same profiles (UUIDs) as before. The profiles kept in
    /mnt/bench_backups first"""
    H.owner_gate("hands", "each radio's own WiFi profiles restored from its backup while the bench reaches it by WiFi")
    res = {}
    try:
        for n, r in _both(o):
            out = res[n] = {}
            with o.step(f"{n}: its WiFi part downloaded, uploaded and restored") as s:
                before = _nm_wifi(r)
                oa.ssh(r, "mkdir -p /mnt/bench_backups && tar czf /mnt/bench_backups/nm_connections.tgz -C "
                          "/etc/NetworkManager system-connections")
                st, blob = _web(r, "/api/backup/download?parts=wifi", binary=True, timeout=60)
                if st != 200 or not blob:
                    raise Refused(f"{n}: the WiFi part's download: {st}")
                st, up = _web(r, "/api/backup/upload", "POST", raw=blob, ctype="application/gzip", timeout=60)
                if st != 200 or not isinstance(up, dict) or "wifi" not in (up.get("parts") or {}):
                    raise Refused(f"{n}: the upload: {st} {_short(up, 100)}")
                with _silent(o, [n], "its WiFi profiles restored from its own backup"):
                    st, rs = _web(r, "/api/backup/restore", "POST", {"parts": ["wifi"], "token": up.get("token")},
                                  timeout=90)
                    time.sleep(10)
                    reach = _web(r, "/api/network")[0] == 200
                    stale = r.stale(5.0)
                if stale:
                    _back(o, n, "after the WiFi restore", 300)
                after = _nm_wifi(r)
                ssids = [x for _, x in after]
                out.update(restored=rs.get("restored") if isinstance(rs, dict) else rs, reachable=reach and not stale,
                           profiles=(len(before), len(after)), one_per_ssid=len(ssids) == len(set(ssids)),
                           same=sorted(u for u, _ in before) == sorted(u for u, _ in after))
                if st != 200 or "wifi" not in (out["restored"] or []):
                    raise Refused(f"{n}: the restore answered {st} {_short(rs, 100)}")
                if not out["reachable"] or not out["one_per_ssid"] or not out["same"]:
                    raise Refused(f"{n}: after the restore: {out}")
                s.confirm(f"restored; reachable; {len(after)} profiles, one per SSID, the same")
        return True, f"each radio's own WiFi part restored in place: {res}", res
    except (Refused, ConnectionError, OSError, subprocess.SubprocessError) as e:
        return False, f"{type(e).__name__}: {e}" if not isinstance(e, Refused) else str(e), res


def t_smartcw(o):
    """The owner plugs the SmartCW into each radio in turn: its link (smartcw*) comes up, the web menu's Operating list
    has SmartCW (http://<radio>:8073/) and port 8073 answers 200 (SmartCW's own page); unplugged, the entry goes"""
    H.owner_gate("hands", "the owner plugs the SmartCW into each radio and unplugs it")
    res = {}
    try:
        for n, r in _both(o):
            out = res[n] = {}
            link = lambda: oa.ssh(r, "ls /sys/class/net | grep smartcw; true").strip()    # noqa: E731
            with _hands(o):
                with o.step(f"{n}: the SmartCW plugged: the menu's entry, port 8073 200") as s:
                    _owner_wait(o, f"OWNER: plug the SmartCW into {n.upper()}", link, 600, [r], every=5.0)
                    time.sleep(3)
                    st, page = _web(r, "/")
                    st2, _ = _web(r, "/", port=8073, timeout=20)
                    out.update(menu="SmartCW" in str(page) and ":8073/" in str(page), port8073=st2)
                    if not out["menu"] or st2 != 200:
                        raise Refused(f"{n}: SmartCW in the menu {out['menu']}, port 8073 {st2}")
                    s.confirm("in the menu; 8073 200")
                with o.step(f"{n}: unplugged: the entry gone") as s:
                    _owner_wait(o, f"OWNER: unplug the SmartCW from {n.upper()}", lambda: not link(), 600, [r],
                                every=5.0)
                    time.sleep(2)
                    st, page = _web(r, "/")
                    out["gone"] = "SmartCW" not in str(page)
                    if not out["gone"]:
                        raise Refused(f"{n}: SmartCW still in the menu after unplugging")
                    s.confirm("gone")
        return True, f"SmartCW's page in the menu while plugged on both: {res}", res
    except (Refused, ConnectionError, OSError, subprocess.SubprocessError) as e:
        return False, f"{type(e).__name__}: {e}" if not isinstance(e, Refused) else str(e), res
    finally:
        oa.home_both(o)


def _wav(path, parts, rate=48000):
    """A mono 16-bit WAV of parts [(kind, seconds)]: 'tone' a 1 kHz tone at -12 dBFS, 'zero' digital silence, 'noise'
    the tone with a little noise in its gaps (never silent)"""
    import wave
    import numpy as np
    chunks = []
    for kind, secs in parts:
        t = np.arange(int(secs * rate)) / rate
        if kind == "zero":
            chunks.append(np.zeros_like(t))
        else:
            x = 0.25 * np.sin(2 * np.pi * 1000 * t)
            if kind == "noise":
                x += 0.003 * np.random.default_rng(1).standard_normal(len(t))
            chunks.append(x)
    x = (np.concatenate(chunks) * 32767).astype("<i2")
    with wave.open(path, "wb") as w:
        w.setnchannels(1)
        w.setsampwidth(2)
        w.setframerate(rate)
        w.writeframes(x.tobytes())


def _mute_run(o, S, page, watch, secs):
    """Headset mute as PTT on (Mic on first): S's overs over secs, the options' status lines seen"""
    import orch_cable as oc
    _in_control(page)
    page.evaluate("document.querySelectorAll('details.ptto').forEach(d => d.open = true)")
    page.click("#mic")
    _wait_page(page, "Mic ready", _chip_js("Mic", "ok"), 20)
    t0 = time.time()
    page.check('[data-o="mute"]')
    said = []
    while time.time() - t0 < secs and not watch.why:
        x = _text(page, ".ptto-st")
        if x and (not said or said[-1] != x):
            said.append(x)
        time.sleep(0.25)
    page.uncheck('[data-o="mute"]')
    S.wait("off the air", lambda: not S.tx, 5)
    return oc.tx_spans(S, t0), said


def t_ptt_mute(o, s, l):
    """s's Panel over https in headless Chromium with a fake microphone (a WAV: 2 s of tone, 3 s of digital silence,
    looped), Mic on, 'Headset mute as PTT' on: it arms after sound then silence; each tone then keys s (0.1 W over the
    cable, l listening) and its silence unkeys it ~1.5 s later (each over 2.5-5.5 s); a microphone never digitally
    silent keys nothing"""
    import orch_cable as oc
    S = o.r[s]
    res = {}
    try:
        d = oc.run_dir(o)
        wav_mute, wav_tone = os.path.join(d, f"ptt_mute_{s}.wav"), os.path.join(d, f"ptt_never_silent_{s}.wav")
        _wav(wav_mute, [("tone", 2.0), ("zero", 3.0), ("tone", 2.0), ("zero", 3.0)])
        _wav(wav_tone, [("noise", 10.0)])
        oc.ensure_alike(o, oc.F_USB, 2, agc=2)
        oc.classic(S)
        bench.ensure(S, {"pwr": H.W})
        with oc.session(o, f"web-ptt-mute {s}", [s], oc.F_USB) as watch:
            oc.role(o, s)
            with o.step(f"{s}: tone, silence, tone: keyed by the sound, unkeyed by the silence") as st:
                with _page(S, "/panel", kind="tx", https=True, wav=wav_mute) as (page, ctx):
                    spans, said = _mute_run(o, S, page, watch, 18)
                lens = [round(b - a, 1) for a, b in spans if b]
                res.update(overs=lens, said=said[-4:])
                if not lens or any(x < 2.5 or x > 5.5 for x in lens):
                    raise Refused(f"{s}: headset mute's overs {lens} s (2.5-5.5 wanted), said {said[-3:]}")
                if not any("armed" in x.lower() for x in said):
                    raise Refused(f"{s}: the options never said it armed ({said[-3:]})")
                st.confirm(f"overs {lens} s")
            with o.step(f"{s}: a microphone never silent: nothing keyed") as st:
                with _page(S, "/panel", kind="tx", https=True, wav=wav_tone) as (page, ctx):
                    spans2, said2 = _mute_run(o, S, page, watch, 12)
                res["never_silent"] = len(spans2)
                if spans2:
                    raise Refused(f"{s}: a never-silent mic keyed {len(spans2)} times")
                st.confirm("none")
        return True, f"headset mute as PTT on {s}: {res}", res
    except Refused as e:
        return False, str(e), res
    except Exception as e:  # noqa: BLE001
        return False, f"{type(e).__name__}: {e}", res
    finally:
        oc.home(o, S)


def t_ptt_bt_headset(o, s, l):
    """The owner's phone with a Bluetooth headset on s's Panel (PTT options: the headset button Play/pause): its button
    keys s (0.1 W over the cable, l listening) and the next press unkeys it; keyed again, the page put out of sight
    (another app) lets the PTT go"""
    import orch_cable as oc
    H.owner_gate("bt", "a phone with a Bluetooth headset paired")
    H.owner_gate("hands", "the owner presses the headset's button and switches the phone's app")
    S = o.r[s]
    res = {}
    try:
        oc.ensure_alike(o, oc.F_USB, 2, agc=2)
        oc.classic(S)
        bench.ensure(S, {"pwr": H.W})
        with oc.session(o, f"web-ptt-bt-headset {s}", [s], oc.F_USB) as watch, _hands(o):
            oc.role(o, s)
            t0 = time.time()
            with o.step(f"{s}: the headset's button keys, the next press unkeys") as st:
                _owner_wait(o, f"OWNER: phone Panel on {s.upper()}, PTT options: headset button Play/pause; press it",
                            lambda: S.tx or watch.why, 600, [S], every=0.2)
                _owner_wait(o, "OWNER: press the headset button again", lambda: (not S.tx) or watch.why, 90, [S],
                            every=0.2)
                st.confirm("keyed and unkeyed")
            with o.step(f"{s}: keyed again, the page out of sight: the PTT let go") as st:
                _owner_wait(o, "OWNER: press it once more, then switch the phone to another app",
                            lambda: S.tx or watch.why, 120, [S], every=0.2)
                t1 = time.time()
                _owner_wait(o, "OWNER: another app on the phone now", lambda: (not S.tx) or watch.why, 90, [S],
                            every=0.2)
                res["let_go_s"] = round(time.time() - t1, 1)
                st.confirm(f"let go after {res['let_go_s']} s")
            res["overs"] = [round(b - a, 1) for a, b in oc.tx_spans(S, t0) if b]
        if watch.why:
            return False, f"the watch stopped it: {watch.why}", res
        return True, f"the headset's button as PTT on {s}: {res}", res
    except Refused as e:
        return False, str(e), res
    finally:
        oc.home(o, S)


# ==== Wavelog against the stand-in on this computer (wavelog-setup-test, -upload-qsos, -station-profile-auto,
#      -offline-queue, -refused-and-edits), and the owner's own read only ====

WL_DIAL = 14200000                  # the test QSOs' dial: 20 m, USB


def _own_call(r):
    c = str(oa.cfg(r, "callsign") or "").strip().upper()
    if not c:
        raise Refused(f"{r.name}: no callsign set: its QSOs have no station call")
    return c


def t_wl_setup(o):
    """On each radio, its Wavelog page pointed at the stand-in: Save with Upload on keeps the URL, the key (said only
    as there), profile 7; Test connection gives the version (api/version and api/auth asked), a read-only key fails
    ('read-only'), a wrong key fails; Load station profiles lists the stand-in's profile with the radio's call; a URL
    to a closed port gives 'no connection' at once, a server that never answers 'no connection' after ~20 s, one that
    answers too slowly 'no answer in 40 s'; another server's URL with the saved key refused ('Another server')"""
    res = {}
    try:
        for n, r in _both(o):
            out = res[n] = {}
            call = _own_call(r)
            mock = _Wavelog(r, profiles=[(7, call)])
            try:
                with _wl_bench(o, r, mock, "7"):
                    with o.step(f"{n}: the page as saved; Test connection: the version; read-only and wrong keys "
                                f"fail") \
                            as s:
                        st, g = _web(r, "/api/wavelog")
                        out["saved"] = isinstance(g, dict) and g.get("enabled") is True and g.get("url") == mock.url \
                            and g.get("key") is True and g.get("station_id") == "7"
                        st1, ok = _web(r, "/api/wavelog/test", "POST", {"url": mock.url, "key": mock.key,
                                                                         "verify_tls": True}, timeout=60)
                        paths = {p.split("/api/")[-1].split("/")[0] for _, _, p in mock.hits}
                        st2, ro = _web(r, "/api/wavelog/test", "POST", {"url": mock.url, "key": mock.ro_key,
                                                                         "verify_tls": True}, timeout=60)
                        st3, wr = _web(r, "/api/wavelog/test", "POST", {"url": mock.url, "key": "q9tstwrongkey00",
                                                                         "verify_tls": True}, timeout=60)
                        out.update(version=(st1, ok.get("version") if isinstance(ok, dict) else ok),
                                   asked=sorted(paths), read_only=(st2, _msg(ro)[:80]), wrong=(st3, _msg(wr)[:80]))
                        if not out["saved"]:
                            raise Refused(f"{n}: the Wavelog page after Save: {_short(g, 160)}")
                        if st1 != 200 or not isinstance(ok, dict) or ok.get("version") != "2.0.3-bench" or \
                                not {"version", "auth"} <= paths:
                            raise Refused(f"{n}: Test connection: {st1} {_short(ok, 80)}, asked {sorted(paths)}")
                        if st2 != 502 or "read-only" not in _msg(ro) or st3 != 502:
                            raise Refused(f"{n}: a read-only key {out['read_only']}, a wrong key {out['wrong']}")
                        s.confirm(f"version {ok.get('version')}; read-only and wrong keys refused")
                    with o.step(f"{n}: Load station profiles: the stand-in's, with the radio's call") as s:
                        st, sl = _web(r, "/api/wavelog/stations", "POST", {"url": mock.url, "key": mock.key,
                                                                            "verify_tls": True}, timeout=60)
                        stations = sl.get("stations", []) if isinstance(sl, dict) else []
                        out["stations"] = [(x.get("id"), x.get("call") == call, x.get("active")) for x in stations]
                        if st != 200 or out["stations"] != [("7", True, True)]:
                            raise Refused(f"{n}: the profiles: {st} {out['stations']}")
                        s.confirm(f"{out['stations']}")
                    with o.step(f"{n}: a closed port, a silent server, a slow one; another server with the saved key") \
                            as s:
                        closed = f"http://{mock.ip}:{_closed_port()}"
                        t0 = time.time()
                        stc, ac = _web(r, "/api/wavelog/test", "POST", {"url": closed, "key": mock.key}, timeout=60)
                        tc = time.time() - t0
                        mock.silent = True
                        t0 = time.time()
                        sts, asl = _web(r, "/api/wavelog/test", "POST", {"url": mock.url, "key": mock.key}, timeout=80)
                        ts = time.time() - t0
                        mock.silent, mock.trickle = False, True
                        t0 = time.time()
                        stt, atr = _web(r, "/api/wavelog/test", "POST", {"url": mock.url, "key": mock.key}, timeout=90)
                        tt = time.time() - t0
                        mock.trickle = False
                        sto, ao = _web(r, "/api/wavelog/test", "POST", {"url": closed, "key": ""}, timeout=30)
                        out.update(closed=(stc, _msg(ac)[:60], round(tc)), silent=(sts, _msg(asl)[:60], round(ts)),
                                   slow=(stt, _msg(atr)[:70], round(tt)), other=(sto, _msg(ao)[:70]))
                        bad = []
                        if stc != 502 or "no connection" not in _msg(ac) or tc > 12:
                            bad.append(f"closed port {out['closed']}")
                        if sts != 502 or "no connection" not in _msg(asl) or not 15 <= ts <= 45:
                            bad.append(f"silent server {out['silent']}")
                        if stt != 502 or "no answer in 40 s" not in _msg(atr) or not 36 <= tt <= 55:
                            bad.append(f"slow server {out['slow']}")
                        if sto != 400 or "Another server" not in _msg(ao):
                            bad.append(f"another server, the saved key {out['other']}")
                        if bad:
                            raise Refused(f"{n}: {bad}")
                        s.confirm(f"no connection at once and after {round(ts)} s; no answer in 40 s; another server "
                                  f"refused")
            finally:
                mock.close()
        return True, f"the Wavelog page's settings and test on both: {res}", res
    except (Refused, ConnectionError, OSError, subprocess.SubprocessError) as e:
        return False, f"{type(e).__name__}: {e}" if not isinstance(e, Refused) else str(e), res
    finally:
        oa.home_both(o)


def _rec_ok(rec, call, own):
    return (rec.get("CALL", "").upper() == call and len(rec.get("TIME_ON", "")) == 6 and rec.get("BAND")
            and rec.get("MODE") and rec.get("STATION_CALLSIGN", "").upper() == own)


def t_wl_upload(o):
    """On each radio, Upload on to the stand-in (profile 7, the radio's call): a QSO logged from the remote (Q9TST, USB:
    SSB) goes within 15 s ('Wavelog: Q9TST uploaded'), once, with its call, its time to the second, its band and mode
    and the radio's call; logged again 'was already there' and Send now sends nothing more; a QSO the server refuses
    (Q7TST) 'Wavelog refused Q7TST' goes to wavelog.failed.adi and is not sent again; the sent QSO's report edited on
    the Logs page goes again ('edit it in Wavelog too'); a refused key keeps QSOs waiting (Q6TST) until the right one;
    over https the stand-in's own certificate refused ('certificate refused') until unticked (Q5TST). The modes of the
    apps (PSK31 as PSK/PSK31, FT4, JS8 and JTTY as MFSK) need those apps' QSOs"""
    res = {}
    try:
        oa.close_both(o)
        oa.align(o, WL_DIAL, 2)             # USB: the remote's log names the QSO SSB on 20 m
        for n, r in _both(o):
            out = res[n] = {}
            own = _own_call(r)
            mock = _Wavelog(r, profiles=[(7, own)], refuse=["Q7TST"])
            mock2 = None
            try:
                with _wl_bench(o, r, mock, "7"):
                    with o.step(f"{n}: Q9TST logged: uploaded within 15 s, its fields") as s:
                        t0 = _log_qso(r, "Q9TST|59|57|BENCH|")
                        try:
                            said = oa.wait_msg(r, t0, r"Wavelog: Q9TST uploaded", 20)
                        except Refused as e:
                            raise Refused(f"{e}; the uploader: {_wl_why(r, mock, t0)}") from e
                        recs = [rec for _, sid, rec in mock.created if rec.get("CALL") == "Q9TST"]
                        out.update(said=said, sent=len(recs), fields=_rec_ok(recs[0], "Q9TST", own) if recs else None,
                                   mode=recs[0].get("MODE") if recs else None, profile=mock.created[0][1] if
                                   mock.created else None)
                        if len(recs) != 1 or not out["fields"] or out["mode"] != "SSB" or out["profile"] != "7":
                            raise Refused(f"{n}: the upload: {out}")
                        s.confirm(f"{said!r}; one record, SSB, profile 7")
                    with o.step(f"{n}: logged again: 'was already there'; Send now sends nothing more") as s:
                        t0 = _log_qso(r, "Q9TST|59|57|BENCH|")
                        said = oa.wait_msg(r, t0, r"Wavelog: Q9TST was already there", 20)
                        posts0 = len(mock.posts)
                        line = _wl_sync(r)
                        out.update(again=said, resend=len(mock.posts) - posts0, sync=line)
                        if out["resend"] or len(mock.created) != 1:
                            raise Refused(f"{n}: Send now sent {out['resend']} more ({line!r}); created "
                                          f"{len(mock.created)}")
                        s.confirm(f"{said!r}; nothing sent again")
                    with o.step(f"{n}: Q7TST refused: said, in wavelog.failed.adi, not sent again") as s:
                        t0 = _log_qso(r, "Q7TST|59|57|BENCH|")
                        said = oa.wait_msg(r, t0, r"Wavelog refused Q7TST", 20)
                        failed = oa.ssh(r, "grep -ic '<call:5>q7tst' /mnt/field/wavelog.failed.adi 2>/dev/null || "
                                           "echo 0").split()[-1]
                        n7 = mock.calls(posts=True).count("Q7TST")
                        _wl_sync(r)
                        out.update(refused=said, failed=failed, q7_posts=(n7, mock.calls(posts=True).count("Q7TST")))
                        if failed == "0" or out["q7_posts"][1] != n7:
                            raise Refused(f"{n}: refused QSO: in failed.adi {failed}, posts {out['q7_posts']}")
                        s.confirm(f"{said!r}; kept in wavelog.failed.adi")
                    with o.step(f"{n}: the sent QSO edited on the Logs page: sent again, 'edit it in Wavelog "
                                f"too'") as s:
                        q = _logs_item(r, "Q9TST")
                        if not q:
                            raise Refused(f"{n}: Q9TST not on the Logs page")
                        q = q[0]
                        st, ans = _web(r, f"/api/logs/{q['file']}/{q['n']}?id={q['id']}", "PUT", {"rst_sent": "55"})
                        if st != 200:
                            raise Refused(f"{n}: the edit: {st} {_msg(ans)}")
                        line = _wl_sync(r)
                        out["edited"] = line
                        if "edit it in Wavelog too" not in line:
                            raise Refused(f"{n}: Send now after the edit: {line!r}")
                        s.confirm(line)
                    with o.step(f"{n}: a refused key: Q6TST waits; the right key: it goes") as s:
                        _wl_save(r, mock, "7", key="q9tstwrongkey00")
                        t0 = _log_qso(r, "Q6TST|59|57|BENCH|")
                        said = oa.wait_msg(r, t0, r"Wavelog: .*waiting", 20)
                        waiting = _wl_queue(r)
                        _wl_save(r, mock, "7")
                        _until_true(f"{n}: Q6TST sent with the right key", lambda: "Q6TST" in mock.calls(), 30, 1.0)
                        out.update(key_refused=said, waiting=waiting, queue_after=_wl_queue(r))
                        if waiting < 1 or out["queue_after"] != 0:
                            raise Refused(f"{n}: a refused key: {said!r}, waiting {waiting}, after "
                                          f"{out['queue_after']}")
                        s.confirm(f"{said!r}; sent with the right key")
                    with o.step(f"{n}: https with a self-signed certificate: refused, then sent unticked") as s:
                        mock2 = _Wavelog(r, profiles=[(7, own)], https=True)
                        _wl_save(r, mock2, "7", verify=True)
                        t0 = _log_qso(r, "Q5TST|59|57|BENCH|")
                        said = oa.wait_msg(r, t0, r"certificate refused", 25)
                        _wl_save(r, mock2, "7", verify=False)
                        _until_true(f"{n}: Q5TST over https unticked", lambda: "Q5TST" in mock2.calls(), 30, 1.0)
                        out["cert"] = said
                        s.confirm(f"{said[:60]!r}; sent unticked")
            finally:
                mock.close()
                if mock2:
                    mock2.close()
        return True, f"QSOs uploaded to Wavelog as they should on both: {res}", res
    except (Refused, ConnectionError, OSError, subprocess.SubprocessError) as e:
        return False, f"{type(e).__name__}: {e}" if not isinstance(e, Refused) else str(e), res
    finally:
        oa.home_both(o)


def t_wl_queue(o):
    """On each radio against the stand-in: Station profile Automatic with no profile of the radio's call: a QSO (Q9TST)
    'Wavelog: no station profile for <its call>, 1 QSO waiting', held in wavelog.queue; the profile added and Send now:
    it goes to that profile. The server unreachable (a closed port): a QSO (Q3TST) 'no connection, 1 QSO waiting' in
    the queue; reachable again (wavelog.conf's URL alone), it goes with the next QSO (Q4TST: '2 QSOs uploaded'); one
    deleted on the Logs page while waiting (Q8TST) never goes. The timers (a minute after the start, every 5 minutes)
    and a QSO without a mode are not waited for"""
    res = {}
    try:
        oa.close_both(o)
        oa.align(o, WL_DIAL, 2)
        for n, r in _both(o):
            out = res[n] = {}
            own = _own_call(r)
            mock = _Wavelog(r, profiles=[(7, "Q8TST")])
            try:
                with _wl_bench(o, r, mock, "auto"):
                    with o.step(f"{n}: Automatic, no profile of its call: the QSO waits; the profile added: it goes") \
                            as s:
                        t0 = _log_qso(r, "Q9TST|59|57|BENCH|")
                        said = oa.wait_msg(r, t0, r"no station profile for \S+, 1 QSO waiting", 20)
                        named = own in said.upper()
                        waiting = _wl_queue(r)
                        mock.profiles.append({"station_id": "9", "station_profile_name": "BENCH 9",
                                              "station_callsign": own, "station_gridsquare": "AA00",
                                              "station_active": "1"})
                        line = _wl_sync(r)
                        prof = [sid for _, sid, rec in mock.created if rec.get("CALL") == "Q9TST"]
                        out.update(named=named, waiting=waiting, sync=line, profile=prof, queue=_wl_queue(r))
                        if not named or waiting != 1 or prof != ["9"] or out["queue"] != 0:
                            raise Refused(f"{n}: Automatic: names its call {named}, waiting {waiting}, sent to {prof} "
                                          f"({line!r}), queue {out['queue']}")
                        s.confirm(f"waited, then to profile 9 ({line!r})")
                    closed = f"http://{mock.ip}:{_closed_port()}"
                    with o.step(f"{n}: unreachable: 'no connection, 1 QSO waiting'; back: it goes with the next QSO") \
                            as s:
                        _wl_save(r, mock, "9", url=closed)
                        time.sleep(2)
                        t0 = _log_qso(r, "Q3TST|59|57|BENCH|")
                        said = oa.wait_msg(r, t0, r"no connection, 1 QSO waiting", 25)
                        w1 = _wl_queue(r)
                        oa.ssh(r, f"sed -i 's#^url=.*#url={mock.url}#' /mnt/field/wavelog.conf")
                        t1 = _log_qso(r, "Q4TST|59|57|BENCH|")
                        said2 = oa.wait_msg(r, t1, r"Wavelog: 2 QSOs uploaded", 25)
                        out.update(offline=said, waiting=w1, next_qso=said2, queue2=_wl_queue(r))
                        if w1 != 1 or {"Q3TST", "Q4TST"} - set(mock.calls()) or out["queue2"] != 0:
                            raise Refused(f"{n}: offline queue {w1}, sent {mock.calls()}, queue after {out['queue2']}")
                        s.confirm(f"{said!r}; {said2!r}")
                    with o.step(f"{n}: a waiting QSO deleted on the Logs page never goes") as s:
                        _wl_save(r, mock, "9", url=closed)
                        time.sleep(2)
                        t0 = _log_qso(r, "Q8TST|59|57|BENCH|")
                        oa.wait_msg(r, t0, r"no connection, 1 QSO waiting", 25)
                        q = _logs_item(r, "Q8TST")
                        if not q:
                            raise Refused(f"{n}: Q8TST not on the Logs page")
                        st, ans = _web(r, "/api/logs/delete", "POST", {"qsos": [{"file": q[0]["file"], "n": q[0]["n"],
                                                                                 "id": q[0]["id"]}]})
                        if st != 200:
                            raise Refused(f"{n}: the delete: {st} {_msg(ans)}")
                        _wl_save(r, mock, "9")          # back on the stand-in: its Save sends what waits
                        time.sleep(8)
                        _wl_sync(r)
                        out.update(deleted_sent="Q8TST" in mock.calls(posts=True), queue3=_wl_queue(r))
                        if out["deleted_sent"] or out["queue3"] != 0:
                            raise Refused(f"{n}: the deleted QSO sent {out['deleted_sent']}, queue {out['queue3']}")
                        s.confirm("never sent, the queue empty")
            finally:
                mock.close()
        return True, f"Wavelog's queue and Automatic profile on both: {res}", res
    except (Refused, ConnectionError, OSError, subprocess.SubprocessError) as e:
        return False, f"{type(e).__name__}: {e}" if not isinstance(e, Refused) else str(e), res
    finally:
        oa.home_both(o)


def t_wl_owner(o):
    """With the owner's own Wavelog set up on the radio (read only: nothing logged, nothing sent): Test connection with
    the saved URL and key gives its version, Load station profiles lists at least one (neither said here)"""
    H.owner_gate("internet", "the owner's own Wavelog server, read only")
    unset = []
    for n, r in _both(o):
        st, g = _web(r, "/api/wavelog")
        if not isinstance(g, dict) or not g.get("url") or not g.get("key"):
            unset.append(n)
    if unset:   # the owner's server and key, which only the owner can enter
        raise Refused(f"needs the owner's word: the owner's own Wavelog (URL and API key) saved on the radio's web "
                      f"Wavelog page; none on {', '.join(unset)}")
    res = {}
    try:
        for n, r in _both(o):
            out = res[n] = {}
            with o.step(f"{n}: the saved Wavelog: its version and profiles") as s:
                st1, v = _web(r, "/api/wavelog/test", "POST", {"url": "", "key": ""}, timeout=60)
                st2, sl = _web(r, "/api/wavelog/stations", "POST", {"url": "", "key": ""}, timeout=60)
                out.update(test=st1, version=bool(isinstance(v, dict) and v.get("version")),
                           profiles=len(sl.get("stations", [])) if isinstance(sl, dict) else 0)
                if st1 != 200 or not out["version"] or not out["profiles"]:
                    raise Refused(f"{n}: the owner's Wavelog: test {st1} {_msg(v)[:80]!r}, {out['profiles']} profiles")
                s.confirm(f"a version, {out['profiles']} profiles")
        return True, f"the owner's Wavelog answers both: {res}", res
    except (Refused, ConnectionError, OSError, subprocess.SubprocessError) as e:
        return False, f"{type(e).__name__}: {e}" if not isinstance(e, Refused) else str(e), res


# ==== What this module covers, and its rows ====

COVERS = {
    "net-wifi-window": (["settings-wireless-wifi-networks"], []),
    "net-hostname": (["hostname-change"], []),
    "net-ntp-clock": ([], ["network-ntp-clock"]),
    "net-ntp-stop-only-ntpd": ([], ["network-ntp-clock"]),
    "net-tailscale-local": (["tailscale-no-logs-priority"], ["tailscale-taildrop-refused"]),
    "net-x6100-wifi-driver": ([], ["network-x6100-8723bu-workaround"]),
    "net-8723bu-ap": (["network-x6100-8723bu-workaround"], []),
    "net-ts-reach": (["tailscale-reach-services", "tailscale-localhost-exposure"], []),
    "net-ts-taildrop": (["tailscale-taildrop-refused"], []),
    "net-ts-off-on": ([], ["tailscale-logout-off"]),
    "net-ts-logout": (["tailscale-logout-off"], []),
    "net-ts-funnel": (["funnel-enable", "funnel-pages-only", "funnel-owns-funnel", "funnel-persist"], []),
    "net-ts-rollback": (["system-update-funnel-off-downgrade"], []),
    "net-wifi-retry": ([], ["network-wifi-auto-retry"]),
    "net-wifi-power": (["settings-wireless-wifi-power"], []),
    "net-wifi-join": ([], ["settings-wireless-wifi-join"]),
    "net-eth-no-gateway": ([], ["ethernet-no-gateway"]),
    "net-usb-tether": ([], ["usb-tethering"]),
    "remote-link-drop": (["link-drop-releases-keys"], []),
    "remote-sessions-admin": (["sessions-revoke", "sessions-tci-forget"], []),
    "remote-funnel-two": (["funnel-max-two"], []),
    "remote-funnel-pause": (["funnel-wrong-key-pause"], []),
    "remote-panel-spots": (["panel-spots"], []),
    "remote-ptt-no-base": (["panel-ptt-refused-no-base-data"], []),
    "df-iq-server": (["df-iq-server"], []),
    "df-iq-slew": (["df-iq-hw-slew"], []),
    "web-df-controls": ([], ["web-df-tune-targets"]),
    "web-df-settings": (["web-df-settings"], []),
    "web-df-layouts": (["web-df-layouts-custom"], []),
    "web-df-bearing-log": (["web-df-bearing-log"], []),
    "web-df-start-letgo": (["web-df-start-letgo"], []),
    "web-df-gps": (["web-df-gps"], []),
    "web-rows-save": (["web-row-save-states"], []),
    "web-panel-options": (["panel-page-options"], []),
    "web-panel-keys": (["panel-keyboard"], []),
    "web-panel-mic": (["panel-browser-mic-not-ready"], []),
    "web-link-bar": (["link-status-bar"], []),
    "web-link-reconnect": (["link-reconnect-backoff"], []),
    "web-link-log": (["link-log-kept-reload"], []),
    "web-ft8-order x6100>x6200": ([], ["ft8-list-order"]),
    "web-ft8-order x6200>x6100": ([], ["ft8-list-order"]),
    "web-screen-keys": (["screen-keyboard"], []),
    "web-gallery-mp4": (["gallery-mp4-convert"], []),
    "web-backup-wifi": (["web-backup-wifi-restore"], []),
    "web-smartcw": (["web-smartcw-link"], []),
    "web-ptt-mute x6100>x6200": (["ptt-option-headset-mute"], []),
    "web-ptt-mute x6200>x6100": (["ptt-option-headset-mute"], []),
    "web-ptt-bt-headset x6100>x6200": (["ptt-option-bt-headset"], []),
    "web-ptt-bt-headset x6200>x6100": (["ptt-option-bt-headset"], []),
    "wl-setup": (["wavelog-setup-test"], []),
    "wl-upload": (["wavelog-refused-and-edits"], ["wavelog-upload-qsos"]),
    "wl-queue": (["wavelog-station-profile-auto"], ["wavelog-offline-queue"]),
    "wl-owner": ([], ["wavelog-setup-test"]),
}


def tests(Test, A, B):
    """orch's Test rows of this module"""
    def both_ways(name, role_fmt, what, fn, est):
        return [Test(f"{name} {s}>{l}", role_fmt.format(S=s.upper(), L=l.upper()), what,
                     lambda o, s=s, l=l: fn(o, s, l), est) for s, l in ((A, B), (B, A))]
    return [
        Test("net-wifi-window", "both RX", "APP > WiFi ('open 108') read, never pressed: Status Connected, wlan0's "
             "address, the network joined marked (*)", t_wifi_window, 60),
        Test("net-hostname", "both RX", "the network name: bad names refused, NAME-test taken and found by mDNS, put "
             "back and the bench's name found again", t_hostname, 150),
        Test("net-ntp-clock", "both RX", "the last start's NTP in ntpdate.log, the clock within 1 s of this "
             "computer's, the clock chip with it (internet)", t_ntp_clock, 20),
        Test("net-ntp-stop-only-ntpd", "both RX", "S49ntp stop/start with ntpd's pidfile naming another process: only "
             "ntpd ended, the other and Tailscale's supervisor kept, ntpd started again", t_ntp_stop_only_ntpd, 60),
        Test("net-tailscale-local", "both RX", "tailscaled: no logs, userspace, lower priority than the GUI and audio, "
             "under 60 MB, DNS untouched, a 1 MB Taildrop inbox (internet)", t_tailscale_local, 20),
        Test("net-x6100-wifi-driver", "both RX", "the X6100 on 8723bu with rtl8xxxu blacklisted and its options",
             t_x6100_wifi_driver, 10),
        Test("net-8723bu-ap", "both RX (the owner joins an access point)", "the X6100 associates with a MediaTek/UniFi "
             "access point on 8723bu (owner)", t_8723bu_ap, 1800),
        Test("net-ts-reach", "both RX", "from this computer over the tailnet: /panel, TCI, the remote view only, gpsd "
             "and Pat's rigctld through userspace Tailscale (internet)", t_ts_reach, 60),
        Test("net-ts-taildrop", "both RX", "2 MB by Taildrop refused, nothing on the root filesystem (internet)",
             t_ts_taildrop, 120),
        Test("net-ts-off-on", "both RX", "Tailscale Off stops tailscaled and keeps the login, On connects again "
             "(internet)", t_ts_off_on, 240),
        Test("net-ts-logout", "both RX (the owner logs in again)", "Log out from the web and on the radio (two "
             "presses) forgets the login, the owner logs in again (internet, owner)", t_ts_logout, 2400),
        Test("net-ts-funnel", "both RX", "Funnel on: Public, the Panel alone on the internet, no callsign, a hand-made "
             "funnel taken off, kept through restarts, gone with Tailscale off (internet, owner)", t_ts_funnel, 1500),
        Test("net-ts-rollback", "both RX (a radio goes back to v0.3.6)", "the step back to v0.3.6 takes Funnel off "
             "first, refused when it cannot (owner, owner_ok_rollback_036)", t_ts_rollback, 900),
        Test("net-wifi-retry", "both RX (the owner's access point off)", "the access point off 3 minutes: both retry "
             "15 s, 30 s, 1, 2 min apart and rejoin by themselves (owner)", t_wifi_retry, 1800),
        Test("net-wifi-power", "both RX (the owner switches WiFi)", "WiFi off and on in Settings > Wireless: WiFi and "
             "Bluetooth together, enabled and powered after (owner)", t_wifi_power, 1200),
        Test("net-wifi-join", "both RX (the owner joins another network)", "a wrong password: four tries, the reason, "
             "wifi.txt without the password (owner)", t_wifi_join, 2400),
        Test("net-eth-no-gateway", "both RX (the owner's cable)", "a USB Ethernet cable without a gateway: WiFi keeps "
             "the internet (owner)", t_eth_no_gateway, 2400),
        Test("net-usb-tether", "both RX (the owner's phone)", "Android USB tethering gives an address, never the "
             "default route (owner)", t_usb_tether, 1800),
        Test("remote-link-drop", "both RX", "a connection holding BAND UP drops: the key let go, one step at most, "
             "nothing replayed at a new connection", t_link_drop, 60),
        Test("remote-sessions-admin", "both RX", "an admin lists sessions and TCI clients, revokes a session (its "
             "socket closed, its token view only), forgets a TCI client (GUI restarted, planned)",
             t_sessions_admin, 240),
        Test("remote-funnel-two", "both RX", "two from the internet at once, the third refused, home still taken, a "
             "waiting one making room", t_funnel_two, 60),
        Test("remote-funnel-pause", "both RX", "ten wrong keys over Funnel pause it 10 min (said on the radio), home "
             "unaffected; a GUI restart (planned) ends it", t_funnel_pause, 180),
        Test("remote-panel-spots", "both RX", "the cluster's spots to a Panel connection, newest first, at most every "
             "3 s; a spot tuned on both (internet)", t_panel_spots, 120),
        Test("remote-ptt-no-base", "both RX (the PTT refused, the transmitter locked)", "the base silent: the PTT "
             "refused 'no data from the base' (owner)", t_ptt_no_base, 1200),
        Test("df-iq-server", "both RX", "the IQ server as Heimdall's on the test source: frames, IQ CLIENT, one "
             "client, FREQ/GAIN/INIT/AGC, closed with page I", t_df_iq_server, 180),
        Test("df-iq-slew", "both RX", "the Kraken's sticks lined up in hardware under an IQ client (a KrakenSDR)",
             t_df_iq_slew, 150),
        Test("web-df-controls", "both RX", "the web DF Tune's calls: typed 24-1766 MHz, channel, presets, FOLLOW, "
             "width, AUTO, other targets, on page I", t_web_df_controls, 180),
        Test("web-df-settings", "both RX", "the web DF settings: Sources 2, averaging, smoothing, rate, gain, squelch, "
             "calibrate, antennas, heading", t_web_df_settings, 150),
        Test("web-df-layouts", "both RX", "the web DF layouts: a custom one saved and used (df_array.txt, CUSTOM), "
             "each layout used, UCA-4 on page I", t_web_df_layouts, 180),
        Test("web-df-bearing-log", "both RX", "the bearing log's CSV: header, rows, rate, the Files page",
             t_web_df_bearing_log, 120),
        Test("web-df-start-letgo", "both RX", "the web DF page starts x6x00-df, keeps it while it polls, releases it "
             "~20 s after, lets the Kraken go at once", t_web_df_start_letgo, 240),
        Test("web-df-gps", "both RX", "the web DF page's GPS block against gpspipe, the Bluetooth GPS choice (GPS)",
             t_web_df_gps, 90),
        Test("web-rows-save", "both RX", "the web list rows' Unsaved / Saving... / Saved, Changed on the radio "
             "meanwhile, the leave warning, Takes effect", t_web_rows, 120),
        Test("web-panel-options", "both RX", "the Panel's Light theme, colours, App mode, Fullscreen kept per browser; "
             "landscape and portrait", t_panel_options, 60),
        Test("web-panel-keys", "both RX (the keys' commands swallowed)", "the Panel's keyboard: arrows tune, Shift "
             "ten, ] volume, Space PTT, none in a field or on a Tab-reached button", t_panel_keys, 60),
        Test("web-panel-mic", "both RX (the PTT refused, the transmitter locked)", "Mic on and not granted: the PTT "
             "says No TX and sends nothing", t_panel_mic, 60),
        Test("web-link-bar", "both RX", "the Panel's link bar green, amber on a stalled link with its age, red when "
             "gone, green again", t_link_bar, 120),
        Test("web-link-reconnect", "both RX", "the Panel's reconnects: remote off and Turn it on, 1-2-4-8-15 s, Try "
             "now, update, unreachable, 'The radio restarted'", t_link_reconnect, 360),
        Test("web-link-log", "both RX", "the Panel's Log kept through a reload; a QSO sent into a gap asked about, "
             "never logged twice", t_link_log, 150),
        *both_ways("web-ft8-order", "{S} TX, {L} RX", "the Panel's FT8 list order flipped and kept after a reload, on "
                   "the listener's decodes of two CQs", t_web_ft8_order, 150),
        Test("web-screen-keys", "both RX (the keys' commands swallowed)", "the Screen page's keyboard: F keys, knobs, "
             "volume, MFK, PTT; none in the picture list or on a Tab-reached button", t_screen_keys, 60),
        Test("web-gallery-mp4", "both RX", "the https Gallery converts a screen recording to MP4 in a browser that "
             "encodes H.264, offers no Convert (and says why) in one that cannot; http points to https", t_gallery, 400),
        Test("web-backup-wifi", "both RX (the owner there)", "each radio's own WiFi part restored: still reachable, "
             "one profile per SSID (owner)", t_backup_wifi, 120),
        Test("web-smartcw", "both RX (the owner plugs it)", "SmartCW in the web menu and on port 8073 while plugged "
             "(owner)", t_smartcw, 1500),
        *both_ways("web-ptt-mute", "{S} TX, {L} RX", "headset mute as PTT with a fake mic: sound keys, digital "
                   "silence unkeys, a never-silent mic keys nothing", t_ptt_mute, 120),
        *both_ways("web-ptt-bt-headset", "{S} TX, {L} RX (the owner's phone keys)", "a Bluetooth headset's button as "
                   "PTT on the owner's phone; out of sight lets go (bt, owner)", t_ptt_bt_headset, 900),
        Test("wl-setup", "both RX", "the Wavelog page against a stand-in on this computer: Save, Test connection, "
             "read-only and wrong keys, profiles, no connection, 40 s, another server", t_wl_setup, 300),
        Test("wl-upload", "both RX", "QSOs uploaded to the stand-in once with their fields, already there, refused "
             "to failed.adi, edits, a refused key, https certificates", t_wl_upload, 400),
        Test("wl-queue", "both RX", "Automatic profile waits for the radio's call's profile; the offline queue goes "
             "with the next QSO; a deleted QSO never goes", t_wl_queue, 300),
        Test("wl-owner", "both RX", "the owner's own Wavelog: its version and profiles, read only (internet)",
             t_wl_owner, 60),
    ]
