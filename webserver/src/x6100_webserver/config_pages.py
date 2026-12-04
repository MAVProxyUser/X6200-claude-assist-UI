"""Routes of the Bands, Digital modes, Time and Files pages, of the plain pages and of the static files.
They join the app of apps.py, which imports this module at its end."""

from datetime import datetime, timezone
try:
    import gzip
except ImportError:   # images built before python3-zlib was selected
    gzip = None
import functools
import json
import os
import re
import subprocess
import urllib.parse

import bottle

from . import freq_lists
from . import settings
from .apps import PACKAGE_DIR, api_error, app, display_call

STATIC_PATH = os.path.join(PACKAGE_DIR, "static")


# Bands and digital mode frequencies (Bands and Digital modes pages; freq_lists.py does the checks)

def json_list(items):
    """A JSON array: bottle makes JSON of dicts only."""
    bottle.response.content_type = 'application/json'
    return json.dumps(items)


def freq_list_change(change, *args, created=False):
    """Runs change(dbcon, ..., request JSON): {"status": "OK"} (201 for a new entry) or 400 with the reason."""
    try:
        data = bottle.request.json
    except ValueError:   # not JSON at all
        data = None
    try:
        found = change(*args, data)
    except freq_lists.Invalid as e:
        return api_error(400, str(e))
    if found is False:
        return api_error(404, "No such frequency")
    if created:
        bottle.response.status = 201
    return {"status": "OK"}


def band_tx(lo, hi):
    """Whether the radio transmits somewhere in [lo, hi] Hz, as the GUI's band_use has it (src/cfg_socket.cpp: HF, the
    transverters that are on); HF alone when the GUI does not answer. For the TX shift on the Bands page."""
    reply = display_call({"cmd": "band_use", "lo": lo, "hi": hi})
    if reply and reply.get("t") == "band_use":
        return reply.get("use") == 2
    return freq_lists.hf_tx(lo, hi)


@app.get('/api/bands')
def bands_get(dbcon):
    return json_list(freq_lists.bands(dbcon))


@app.put('/api/bands')
def bands_add(dbcon):
    return freq_list_change(functools.partial(freq_lists.add_band, band_tx=band_tx), dbcon, created=True)


@app.post('/api/bands/<band_id:int>')
def bands_set(band_id, dbcon):
    old = next((b for b in freq_lists.bands(dbcon) if b["id"] == band_id), None)
    reply = freq_list_change(functools.partial(freq_lists.update_band, band_tx=band_tx), dbcon, band_id)
    new = next((b for b in freq_lists.bands(dbcon) if b["id"] == band_id), None)
    shift = (new or {}).get("params", {}).get("tx_shift", 0)
    if old and new and shift != old["params"].get("tx_shift", 0):
        # the GUI reads a band's parameters at a band switch: the band it is on told (cfg_socket.cpp band_shift),
        # this change committed first, the GUI writing the same two rows as it applies it
        dbcon.commit()
        display_call({"cmd": "band_shift", "id": band_id, "hz": shift})
    return reply


@app.delete('/api/bands/<band_id:int>')
def bands_remove(band_id, dbcon):
    freq_lists.delete_band(dbcon, band_id)
    return {"status": "OK"}


@app.get('/api/digital_modes')
def freqs_get(dbcon):
    return json_list(freq_lists.digital_modes(dbcon))


@app.get('/api/digital_modes/lists')
def freqs_keyboard():
    """What the band keys of PSK, Olivia and JTTY step through, as the GUI has it (src/digi_freqs.c): the band plan in
    use ("plan", "region") and "lists", by type, of [Hz, 1 for the user's own]. Only the GUI knows its region and its
    built-in lists"""
    reply = display_call({"cmd": "digi_lists"})
    if not reply or reply.get("t") != "digi_lists":
        return api_error(503, "Radio GUI not reachable")
    reply.pop("t", None)
    return reply


@app.put('/api/digital_modes')
def freqs_add(dbcon):
    return freq_list_change(freq_lists.add_digital_mode, dbcon, created=True)


@app.post('/api/digital_modes/<mode_id:int>')
def freqs_set(mode_id, dbcon):
    return freq_list_change(freq_lists.update_digital_mode, dbcon, mode_id)


@app.delete('/api/digital_modes/<mode_id:int>')
def freqs_remove(mode_id, dbcon):
    freq_lists.delete_digital_mode(dbcon, mode_id)
    return {"status": "OK"}


# Static files, plain pages and the file browser

@app.get('/static/<filepath:path>')
def static_files(filepath):
    # The radio's WiFi is slow: send static files gzipped and let the browser keep them
    response = bottle.static_file(filepath, root=STATIC_PATH)
    if isinstance(response, bottle.HTTPError) or response.status_code != 200:
        return response
    response.set_header('Cache-Control', 'max-age=86400')
    # A JPEG or a PNG is compressed already: gzip would only cost the radio its time and a copy in memory
    if gzip and 'gzip' in bottle.request.headers.get('Accept-Encoding', '') \
            and not filepath.lower().endswith(('.jpg', '.jpeg', '.png')):
        if filepath not in _gzip_cache:
            with open(os.path.join(STATIC_PATH, filepath), 'rb') as f:
                _gzip_cache[filepath] = gzip.compress(f.read())
        response.body.close()
        response.body = _gzip_cache[filepath]
        response.set_header('Content-Encoding', 'gzip')
        response.set_header('Content-Length', str(len(response.body)))
    return response


_gzip_cache = {}


@app.get('/')
@app.get('/<view:re:bands|digital_modes|time>')
def plain_page(view='index'):
    """Pages that are only their template: the data comes from the API."""
    return bottle.template(view)


def secret_places():
    """The files and folders of the DATA partition that hold secrets (apps.py, SECRET_HIDDEN): the keys of the
    Wavelog and Field pages, the Zello account and developer key, SVXConnect's key and certificate (all of its pki/
    folder), the HTTPS server's private key, the remote's paired sessions' tokens, the DMR hotspot password, the copy of the WiFi passwords, the SSH host
    keys and root's SSH files made at each power-off and the Bluetooth link keys (backups/: backup.tgz, bluetooth.tgz), an
    uploaded backup while it waits for Restore (its WiFi passwords) and the WiFi networks a restore replaced"""
    files = [os.path.join(settings.FIELD_DIR, n + tmp) for n in ("wavelog.conf", "qrz.conf", "hota.conf", "wwff.conf")
             for tmp in ("", ".tmp")]
    files += [os.path.join(settings.ZELLO_DIR, n + tmp) for n in ("account.conf", "private_key.pem")
              for tmp in ("", ".tmp")]
    # the HTTPS server's private key: whoever has it can pass for the radio's https pages and read a paired
    # browser's traffic (it was served here up to v0.3.12.46, 2026-11-22); its certificate stays downloadable
    files += [os.path.join(settings.CERT_DIR, "key.pem" + tmp) for tmp in ("", ".tmp")]
    files += [os.path.join(settings.DMR_DIR, "password" + tmp) for tmp in ("", ".tmp")]
    # the remote's paired sessions (the GUI's remote_server.c, REMOTE_SESSIONS) and its copy: each line a session's
    # token, some allowed to operate and transmit; served here to anyone on the network up to v0.3.12.47 (the suite's
    # files-secrets test, 2026-11-23)
    files += [os.path.join(settings.FILEBROWSER_PATH, "remote_sessions.conf" + tmp) for tmp in ("", ".bak", ".tmp")]
    folders = [os.path.join(settings.FILEBROWSER_PATH, "backups"), settings.BACKUP_WORK,
               os.path.join(settings.BACKUP_SAFETY, "wifi"), os.path.join(settings.SVX_DIR, "pki")]
    return files, folders


def same(a, b):
    try:
        return os.path.samefile(a, b)
    except OSError:
        return False


def secret_file(path, places=None):
    """path is one of secret_places, or in one of its folders. Told by the file itself, not by its name: the DATA
    partition is FAT, where WAVELOG.CONF and the short name WAVELO~1.CON open wavelog.conf too"""
    files, folders = places or secret_places()
    if any(same(path, f) for f in files):
        return True
    d = path
    while True:
        if any(same(d, f) for f in folders):
            return True
        up = os.path.dirname(d)
        if up == d:
            return False
        d = up


@app.get('/files/')
@app.get('/files/<filepath:path>')
@app.get('/files/<filepath:path>/')   # kept for old links: the route above takes the slash too
def file_browser(filepath=''):
    """The DATA partition (FILEBROWSER_PATH): a folder lists its entries, a file is downloaded.
    Nothing outside it: no '..' above it, no absolute path. A file that holds a secret (secret_file) is listed
    without a link and never sent."""
    root = os.path.abspath(settings.FILEBROWSER_PATH)
    target = os.path.abspath(os.path.join(root, filepath.lstrip('/')))
    if os.path.commonpath([root, target]) != root or filepath.startswith('/'):
        raise bottle.HTTPError(403, 'Access denied.')
    places = secret_places()
    if os.path.isfile(target) and secret_file(target, places):
        raise bottle.HTTPError(403, 'This file holds passwords or keys the radio keeps to itself: it is not '
                                    'downloaded here. The pages that use them say only whether one is set.')
    if os.path.isfile(target):
        os.sync()   # what the GUI has just written, complete
        response = bottle.static_file(os.path.relpath(target, root), root=root, download=True)
        response.set_header('Cache-Control', 'private, no-cache, no-store')
        return response
    try:
        names = sorted(os.listdir(target))
    except OSError:
        raise bottle.HTTPError(404, 'Not found')
    folders = {n for n in names if os.path.isdir(os.path.join(target, n))}
    files = [n for n in names if n not in folders]
    return bottle.template('files', dirs=[n for n in names if n in folders], files=files, href=urllib.parse.quote,
                           locked={n for n in files if secret_file(os.path.join(target, n), places)})


# Time page: the radio clock (set by hand or by NTP) and its timezone (/etc/localtime)

ZONE_NAME = re.compile(r'[A-Za-z0-9_+-]+(/[A-Za-z0-9_+-]+)*')    # Europe/Rome, Etc/GMT+1: no '..', no '/' first
NTP_SERVER = re.compile(r'[A-Za-z0-9][A-Za-z0-9.:-]{0,252}')     # name or address, never an ntpdate option


def time_request():
    try:
        data = bottle.request.json
    except ValueError:
        data = None
    return data if isinstance(data, dict) else {}


@app.get('/api/get_time')
def clock_get():
    return {"server_time": datetime.now(timezone.utc).isoformat()}


def clock_from_ntp(server):
    if not isinstance(server, str) or not NTP_SERVER.fullmatch(server):
        return api_error(400, "Invalid NTP server address")
    try:
        r = subprocess.run(["ntpdate", "-u", server], capture_output=True, timeout=20)
    except subprocess.TimeoutExpired:
        return api_error(500, "NTP update timeout")
    except OSError as e:
        return api_error(500, f"NTP update failed: {e}")
    if r.returncode != 0:
        return api_error(500, "NTP update failed: " + r.stderr.decode(errors="replace"))
    return {"status": "success", "msg": "NTP update successful"}


@app.post('/api/update_time')
def clock_set():
    """update_mode "ntp" with server_address, or "manual" with manual_time "YYYY-MM-DD HH:MM:SS" (radio local time)."""
    data = time_request()
    how = data.get("update_mode")
    if not how:
        return api_error(400, "update_mode is required")
    if how == "ntp":
        return clock_from_ntp(data.get("server_address"))
    if how != "manual":
        return api_error(400, f"unknown update_mode: {how}")
    when = data.get("manual_time")
    if not when:
        return api_error(400, "manual_time is required")
    try:
        when = datetime.strptime(when, "%Y-%m-%d %H:%M:%S")
        subprocess.run(["date", "-s", when.strftime("%Y-%m-%d %H:%M:%S")], check=True)
    except (TypeError, ValueError, OSError, subprocess.SubprocessError) as e:
        return api_error(500, f"Failed to set manual time: {e}")
    return {"status": "success", "msg": "Server time updated manually"}


def zone_rule(path):
    """A zone database file's rule as a POSIX TZ string ("CET-1CEST,M3.5.0,M10.5.0/3"): the last line TZif version 2
    and up end with; None without one"""
    try:
        with open(path, "rb") as f:
            f.seek(0, os.SEEK_END)
            f.seek(max(0, f.tell() - 160))
            tail = f.read()
    except OSError:
        return None
    if not tail.endswith(b"\n") or b"\n" not in tail[:-1]:
        return None
    rule = tail[:-1].rpartition(b"\n")[2]
    try:
        return rule.decode("ascii") or None
    except UnicodeDecodeError:
        return None


def clock_rule():
    """The radio's clock's zone (the GUI's, /mnt/tz.conf), None when none was ever chosen"""
    try:
        with open(settings.TZ_CONF, errors="replace") as f:
            return f.readline().strip() or None
    except OSError:
        return None


@app.get('/api/get_timezone')
def zone_get():
    """The zone name of the /etc/localtime link ("Etc/UTC", "Europe/Rome"); "clock": the radio's clock's zone rule
    (tz.conf), "in_step": whether the two keep the same time (the GUI links /etc/localtime to a zone it chooses, this
    page writes tz.conf: they differ only on a GUI older than 2026-11-29)"""
    path = os.path.realpath(settings.LOCALTIME)
    if not os.path.exists(path):
        return api_error(500, f"Failed to fetch timezone: {settings.LOCALTIME} is missing")
    marker = "/posix/" if "/posix/" in path else "/zoneinfo/"
    clock = clock_rule()
    return {"timezone": path.rpartition(marker)[2], "clock": clock,
            "in_step": clock is None or zone_rule(path) == clock}


@app.post('/api/set_timezone')
def zone_set():
    zone = time_request().get("timezone")
    if not zone:
        return api_error(400, "Timezone is required")
    target = os.path.join(settings.ZONEINFO, str(zone))
    if not (isinstance(zone, str) and ZONE_NAME.fullmatch(zone) and os.path.isfile(target)):
        return api_error(400, f"Invalid timezone: {zone}")
    rule = zone_rule(target)
    if not rule:
        return api_error(400, f"Invalid timezone: {zone} (no rule in its file)")
    tmp = settings.LOCALTIME + ".new"
    # a new link renamed over the old one: never a moment without /etc/localtime; the same zone left as it is
    if os.path.realpath(settings.LOCALTIME) != os.path.realpath(target):
        try:
            if os.path.lexists(tmp):
                os.remove(tmp)
            os.symlink(target, tmp)
            os.replace(tmp, settings.LOCALTIME)
        except OSError as e:
            return api_error(500, f"Failed to set timezone: {e}")
    # and the radio's clock (the GUI's zone, which it takes from tz.conf within 2 s): the manual's "timezone" is the
    # radio's; before 2026-11-29 only the system's link changed, the clock at the top right did not
    if clock_rule() != rule:
        try:
            with open(settings.TZ_CONF + ".new", "w") as f:
                f.write(rule + "\n")
            os.replace(settings.TZ_CONF + ".new", settings.TZ_CONF)
        except OSError as e:
            return api_error(500, f"Timezone set for the system, not the radio's clock: {e}")
    return {"status": "success", "msg": "Timezone updated successfully"}
