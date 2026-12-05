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


def skirt_carrier(o, s, l, w=None):
    """s's CW carrier (its base keys TCI CW 'TTTTT' at 5 WPM, 0.1 W or w) in l's CW audio: each dah's middle judged,
    its skirt 100-155 Hz off per 55 Hz (the higher side) at most SKIRT_MAX_DBC or its base's own figure (H.BASE_SKIRT:
    the X6200's carrier wanders in phase with none of our audio in it), its phase wander said with it"""
    import orch_cable as oc
    from tones import peak
    res = {}
    info = {}
    try:
        text, _ = oc.cw_over(o, s, l, CARRIER_TEXT, f"skirt-carrier {s}", sender_cfg={"key_speed": CARRIER_WPM},
                             info=info, w=w)
        res["decoded"] = text
        path = info.get("wav")
        if not path:
            return False, f"{l}'s audio of the carrier not recorded", res
        with wave.open(path) as wf:
            fs = wf.getframerate()
            x = np.frombuffer(wf.readframes(wf.getnframes()), "<i2").astype(float) / 32768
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
        skirts = ", ".join(str(r["skirt_100_dbc"]) for r in rows)
        wander = ", ".join(str(r.get("calm_phase_deg") or r.get("burst_phase_deg")) for r in rows)
        said = f"{s}'s CW carrier at {w or H.W} W in {l}'s audio ({pitch:.0f} Hz), {len(rows)} dahs: the skirt " \
               f"100-155 Hz off per 55 Hz (dBc, the higher side) {skirts}; the phase wander (deg rms) {wander}"
        base = H.base_skirt(s, "carrier", w, worst)
        own = H.BASE_SKIRT.get((s, "carrier", 1.0 if (w or H.W) >= 0.5 else 0.1))
        if base is False:
            return False, f"{said}: over {H.SKIRT_MAX_DBC} dBc" + \
                (f", past its base's own figure ({own[0]} dBc)" if own else ""), res
        if base:
            res["base"] = base
            return True, f"{said}: over {H.SKIRT_MAX_DBC} dBc but {base}", res
        return True, said, res
    except Refused as e:
        return False, str(e), res


COVERS = {
    "skirt-carrier": ([], ["tx-tci-transmit-level"]),
    "skirt-carrier-1w": ([], ["tx-tci-transmit-level"]),
    "skirt-tone-1w": ([], ["tx-tci-transmit-level"]),
    "skirt-tone-quiet": ([], ["tx-tci-transmit-level"]),
}

# Whose skirt, 2026-12-05 (answered: the bases', H.BASE_SKIRT; each test passes an over within its base's figure,
# said as the base's, and fails one past it): at 0.1 W the X6200's CW carrier came with phase modulation at 77 Hz and
# its harmonics (-23 dBc 100-155 Hz off), the X6100's TCI tone with AM and PM at 61 Hz (-34 dBc), each the same on
# 11-28 on another supply; the other radio's carrier and tone were clean. The X6200's base caps the power under 1 W with a loop on the
# envelope (tx_player.c: FT8 at 0.1 W -25 to -31 dBc, -44 at 1 W, 11-25) and keys CW itself. At 1 W, and at 0.1 W
# with a third of the tone's level: which skirts are the bases' low-power control and which the GUI's audio level
SKIRT_1W = 1.0
SKIRT_OVERS_DIAG = 4


def tests(Test, A, B):
    return [
        Test(f"skirt-carrier {A}>{B}", f"{A.upper()} TX, {B.upper()} RX", f"the {A.upper()}'s plain CW carrier (TCI "
             f"CW 'TTTTT' at 5 WPM, 0.1 W: no audio path) in the {B.upper()}'s CW audio: each dah's skirt 100-155 Hz "
             f"off at most SKIRT_MAX_DBC or the base's own (BASE_SKIRT), its phase wander said",
             lambda o: skirt_carrier(o, A, B), 60),
        Test(f"skirt-carrier {B}>{A}", f"{B.upper()} TX, {A.upper()} RX", f"the same the other way: the "
             f"{B.upper()}'s carrier in the {A.upper()}'s CW audio", lambda o: skirt_carrier(o, B, A), 60),
    ] + [t for s, l in ((A, B), (B, A)) for t in (
        Test(f"skirt-carrier-1w {s}>{l}", f"{s.upper()} TX, {l.upper()} RX", f"the {s.upper()}'s plain CW carrier at "
             f"{SKIRT_1W:g} W (over the bases' low-power loops) in the {l.upper()}'s CW audio: each dah's skirt "
             f"100-155 Hz off at most SKIRT_MAX_DBC or the base's own (BASE_SKIRT)",
             lambda o, s=s, l=l: skirt_carrier(o, s, l, w=SKIRT_1W), 60),
        Test(f"skirt-tone-1w {s}>{l}", f"{s.upper()} TX, {l.upper()} RX", f"the {s.upper()}'s TCI tone (1500 Hz, "
             f"0.3 of full scale) at {SKIRT_1W:g} W in the {l.upper()}'s audio over {SKIRT_OVERS_DIAG} overs: each "
             f"over's skirt 100-155 Hz off at most SKIRT_MAX_DBC or the base's own (BASE_SKIRT, the X6200's "
             f"phase-wander bursts)",
             lambda o, s=s, l=l: H.spur_test(o, s, l, runs=((3, 0.3),) * SKIRT_OVERS_DIAG,
                                             skirt_max=H.SKIRT_MAX_DBC, w=SKIRT_1W), 120),
        Test(f"skirt-tone-quiet {s}>{l}", f"{s.upper()} TX, {l.upper()} RX", f"the {s.upper()}'s TCI tone at 0.1 W "
             f"with 0.1 of full scale (a third of skirt levels' level) in the {l.upper()}'s audio over "
             f"{SKIRT_OVERS_DIAG} overs: each over's skirt 100-155 Hz off at most SKIRT_MAX_DBC or the base's own "
             f"(BASE_SKIRT)",
             lambda o, s=s, l=l: H.spur_test(o, s, l, runs=((3, 0.1),) * SKIRT_OVERS_DIAG,
                                             skirt_max=H.SKIRT_MAX_DBC), 120))]
