"""Whose skirt (2026-11-28): skirt x6100 levels read the X6100's TCI tone in the X6200's audio with a steady -34 dBc
skirt 100-155 Hz off and 3 degrees rms of phase wander in every over; the other way the X6200's tone in the X6100's
audio read -50 with a burst now and then (11-27). The skirt is the sender's audio path (TCI into its modulator), its
transmitter's oscillator, or the listener's receiver. A plain CW carrier has no audio path: the sender's base keys it
(TCI CW 'TTTTT' at 5 WPM, 0.72 s dahs), the listener's CW audio of each dah judged as the tone tests judge theirs. A
carrier as clean as SKIRT_MAX_DBC where the tone was not says the sender's audio path; the same skirt says its RF
or the listener. Both ways, each its own test"""
import math
import wave

import numpy as np

from bench import Refused

H = None                        # the running orch module (orch.py sets it)

CARRIER_TEXT = "TTTTT"          # five dahs
CARRIER_WPM = 5                 # 0.72 s each: a 0.5 s window of skirt_bursts in each


def _marks(x, fs, pitch):
    """[(start, end)] seconds of the tone's marks at pitch (its 10 ms envelope within 6 dB of its top)"""
    t = np.arange(len(x)) / fs
    y = x * np.exp(-2j * np.pi * pitch * t)
    k = max(fs // 100, 1)
    step = max(fs // 500, 1)
    env = np.abs(np.convolve(y, np.ones(k) / k, "same"))[::step]
    db = 20 * np.log10(env + 1e-9)
    on = db > np.percentile(db, 99) - 6
    out, i = [], 0
    while i < len(on):
        j = i
        while j < len(on) and on[j] == on[i]:
            j += 1
        if on[i]:
            out.append((i * step / fs, j * step / fs))
        i = j
    return out


def _band(seg, fw, a, b, fs):
    """The power from a to b Hz off the tone fw, the higher side, dB under the tone's (as spur_test's band())"""
    w = np.hanning(len(seg))
    nfft = 1 << (int(math.ceil(math.log2(len(seg)))) + 1)
    P = np.abs(np.fft.rfft(seg * w, nfft)) ** 2
    fr = np.fft.rfftfreq(nfft, 1 / fs)
    t_ = np.abs(fr - fw) <= 3
    lo_ = (fr >= fw - b) & (fr <= fw - a)
    hi_ = (fr >= fw + a) & (fr <= fw + b)
    return round(10 * math.log10(max(P[lo_].sum(), P[hi_].sum()) / P[t_].sum()), 1)


def skirt_carrier(o, s, l):
    """s's CW carrier (its base keys TCI CW 'TTTTT' at 5 WPM, 0.1 W) in l's CW audio: each dah's middle judged, its
    skirt 100-155 Hz off per 55 Hz (the higher side) at most SKIRT_MAX_DBC, its phase wander said with it"""
    import orch_cable as oc
    from tones import peak
    res = {}
    info = {}
    try:
        text, _ = oc.cw_over(o, s, l, CARRIER_TEXT, f"skirt-carrier {s}", sender_cfg={"key_speed": CARRIER_WPM},
                             info=info)
        res["decoded"] = text
        path = info.get("wav")
        if not path:
            return False, f"{l}'s audio of the carrier not recorded", res
        with wave.open(path) as w:
            fs = w.getframerate()
            x = np.frombuffer(w.readframes(w.getnframes()), "<i2").astype(float) / 32768
        res["wav"] = path
        spec = np.abs(np.fft.rfft(x * np.hanning(len(x))))
        fr = np.fft.rfftfreq(len(x), 1 / fs)
        m = (fr >= 200) & (fr <= 1500)
        pitch = float(fr[m][int(np.argmax(spec[m]))])
        rows = []
        for a, b in _marks(x, fs, pitch):
            if b - a < 0.55:
                continue
            seg = x[int((a + 0.06) * fs):int((b - 0.06) * fs)]
            fw, lw = peak(seg, pitch, 40)
            if fw is None:
                continue
            row = {"secs": round(b - a, 2), "tone_hz": round(fw, 1), "tone_dbfs": round(lw, 1),
                   "skirt_100_dbc": _band(seg, fw, 100, 155, fs)}
            row.update(H.skirt_bursts(seg, fw, fs))
            rows.append(row)
        res["dahs"] = rows
        if len(rows) < 3:
            return False, f"{l} heard {len(rows)} dahs of {s}'s carrier long enough to judge (of 5; pitch " \
                          f"{pitch:.0f} Hz, decoded {text!r})", res
        worst = max(r["skirt_100_dbc"] for r in rows)
        said = f"{s}'s CW carrier in {l}'s audio ({pitch:.0f} Hz), {len(rows)} dahs: the skirt 100-155 Hz off per " \
               f"55 Hz (dBc, the higher side) {', '.join(str(r['skirt_100_dbc']) for r in rows)}; the phase wander " \
               f"(deg rms) {', '.join(str(r.get('calm_phase_deg') or r.get('burst_phase_deg')) for r in rows)}"
        if worst > H.SKIRT_MAX_DBC:
            return False, f"{said}: over {H.SKIRT_MAX_DBC} dBc", res
        return True, said, res
    except Refused as e:
        return False, str(e), res


COVERS = {
    "skirt-carrier": ([], ["tx-tci-transmit-level"]),
}


def tests(Test, A, B):
    return [
        Test(f"skirt-carrier {A}>{B}", f"{A.upper()} TX, {B.upper()} RX", f"the {A.upper()}'s plain CW carrier (TCI "
             f"CW 'TTTTT' at 5 WPM, 0.1 W: no audio path) in the {B.upper()}'s CW audio: each dah's skirt 100-155 Hz "
             f"off at most SKIRT_MAX_DBC, its phase wander said (whose is skirt x6100 levels' -34 dBc)",
             lambda o: skirt_carrier(o, A, B), 60),
        Test(f"skirt-carrier {B}>{A}", f"{B.upper()} TX, {A.upper()} RX", f"the same the other way: the "
             f"{B.upper()}'s carrier in the {A.upper()}'s CW audio", lambda o: skirt_carrier(o, B, A), 60),
    ]
