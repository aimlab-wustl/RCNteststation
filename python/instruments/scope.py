# Project: Automated Analog and Neuromorphic Integrated Circuits Test Station
# Author: Kaiyuan (Sam) Kang, together with Alson Yau and Simon He
#
# Licensing Terms: This program is licensed under the Creative Commons
# Attribution-NonCommercial 4.0 International License (CC BY-NC 4.0).
# You are free to share and adapt this program for noncommercial purposes,
# provided that appropriate credit is given, a link to the license is provided,
# and any modifications are indicated. Commercial use requires a separate
# license from the copyright holder. See the LICENSE file for the complete
# license terms.
#
# NO WARRANTY: BECAUSE THE PROGRAM IS LICENSED FREE OF CHARGE, THERE IS NO
# WARRANTY FOR THE PROGRAM, TO THE EXTENT PERMITTED BY APPLICABLE LAW.
# EXCEPT WHEN OTHERWISE STATED IN WRITING, THE COPYRIGHT HOLDERS AND/OR
# OTHER PARTIES PROVIDE THE PROGRAM "AS IS" WITHOUT WARRANTY OF ANY KIND,
# EITHER EXPRESSED OR IMPLIED, INCLUDING, BUT NOT LIMITED TO, THE IMPLIED
# WARRANTIES OF MERCHANTABILITY AND FITNESS FOR A PARTICULAR PURPOSE. THE
# ENTIRE RISK AS TO THE QUALITY AND PERFORMANCE OF THE PROGRAM IS WITH YOU.
# SHOULD THE PROGRAM PROVE DEFECTIVE, YOU ASSUME THE COST OF ALL NECESSARY
# SERVICING, REPAIR, OR CORRECTION. IN NO EVENT, UNLESS REQUIRED BY
# APPLICABLE LAW OR AGREED TO IN WRITING, WILL ANY COPYRIGHT HOLDER OR ANY
# OTHER PARTY WHO MAY MODIFY AND/OR REDISTRIBUTE THE PROGRAM BE LIABLE TO
# YOU FOR DAMAGES, INCLUDING ANY GENERAL, SPECIAL, INCIDENTAL, OR
# CONSEQUENTIAL DAMAGES ARISING OUT OF THE USE OR INABILITY TO USE THE
# PROGRAM (INCLUDING, BUT NOT LIMITED TO, LOSS OF DATA, DATA BEING
# RENDERED INACCURATE, LOSSES SUSTAINED BY YOU OR THIRD PARTIES, OR A
# FAILURE OF THE PROGRAM TO OPERATE WITH ANY OTHER PROGRAMS), EVEN IF SUCH
# HOLDER OR OTHER PARTY HAS BEEN ADVISED OF THE POSSIBILITY OF SUCH
# DAMAGES.
#
# ============================================================
# instruments/scope.py  —  what every oscilloscope can do
# ============================================================
"""Oscilloscope interface shared by all brands. The brand files (tektronix.py, keysight.py,
rigol.py, siglent.py) fill in the commands; a script uses the same calls on any of them:

    scope = connect("scope")
    scope.autoset()
    scope.channel(1, scale=0.5, coupling="DC")          # 0.5 V/div; only what you give is changed
    scope.timebase(scale=200e-6)                        # 200 us/div
    scope.trigger(source=1, level=0.0, slope="rise", mode="auto")
    t, v = scope.read_waveform(1)                       # seconds, volts (t = 0 at the trigger)
    f = scope.measure("freq", 1)                        # Hz (None if the scope has no value)
    p = scope.measure("phase", 1, 2)                    # degrees from CH1 to CH2
    waves = scope.capture([1, 2], single=True)          # {1: (t, v), 2: (t, v)} from one acquisition
    scope.screenshot("screen.png")

Measurements: freq, period, pk2pk, amplitude, mean, rms, crms, max, min, high, low, rise, fall,
pduty, nduty, pwidth, nwidth, povershoot, novershoot, phase, delay (and common aliases such as
vpp, duty, width, overshoot).
"""

import re
import time

import numpy as np

from .core import Instrument, InstrumentError, number, save_waveforms

perf = time.perf_counter

UNITS = dict(freq="Hz", period="s", pk2pk="V", amplitude="V", mean="V", rms="V", crms="V", max="V", min="V",
             high="V", low="V", rise="s", fall="s", pduty="%", nduty="%", pwidth="s", nwidth="s",
             povershoot="%", novershoot="%", phase="deg", delay="s")
ALIASES = {"frequency": "freq", "vpp": "pk2pk", "peak2peak": "pk2pk", "amp": "amplitude", "average": "mean",
           "cycle_rms": "crms", "maximum": "max", "minimum": "min", "rise_time": "rise", "risetime": "rise",
           "fall_time": "fall", "falltime": "fall", "duty": "pduty", "width": "pwidth", "overshoot": "povershoot"}
TWO_SOURCE = ("phase", "delay")


def meas_key(kind):
    """'Vpp' / 'PK2Pk' / 'pk2pk' -> 'pk2pk'."""
    k = str(kind).strip().lower()
    k = ALIASES.get(k, k)
    if k not in UNITS:
        raise ValueError(f"unknown measurement {kind!r}; use one of {', '.join(UNITS)}")
    return k


def slope_word(slope):
    """'rise' / 'RISe' / 'pos' -> 'RISE'; 'fall' / 'neg' -> 'FALL'; 'either' -> 'EITHER'."""
    s = str(slope).strip().upper()
    return "FALL" if s.startswith(("FALL", "NEG")) else "EITHER" if s.startswith(("EIT", "ALT", "BOTH")) else "RISE"


def acq_word(mode):
    """'sample' / 'SAMple' / 'normal' -> 'SAMPLE'; also 'AVERAGE', 'HIRES', 'PEAK'."""
    m = str(mode).strip().upper()
    return "AVERAGE" if m.startswith("AVE") else "HIRES" if m.startswith(("HIR", "HRES", "ERES", "HIGH")) else \
        "PEAK" if m.startswith("PEAK") else "SAMPLE"


class Scope(Instrument):
    """Oscilloscope. Channels are numbered from 1. Brand drivers implement the commands; the
    functions below the line "built on the above" work the same for all of them."""

    kind = "scope"
    SRC = "CH{}"                        # how this scope names channel n in commands
    MEAS = {}                           # measurement key -> this scope's name for it
    MEAS_TYPES = tuple(UNITS)           # choices for a GUI
    RECORD_LENGTHS = (1_000, 10_000, 100_000, 1_000_000)

    @classmethod
    def channels_for(cls, model):
        base = re.sub(r"[A-Z\-+]+$", "", model)           # 'TBS1052B-EDU' -> 'TBS1052'
        d = int(base[-1]) if base[-1:].isdigit() else 4
        return d if d in (2, 4, 6, 8) else 4

    def src(self, x):
        """1 / 'CH1' / 'C1' / 'CHAN1' -> this scope's name for channel 1; others ('MATH') pass through."""
        s = str(x).strip().upper()
        m = re.fullmatch(r"(?:CH|CHAN|CHANNEL|C)?\s*(\d)", s)
        return self.SRC.format(int(m.group(1))) if m else s

    @staticmethod
    def ch_number(name):
        """'CHAN2' / 'C2' / 'CH2' -> 'CH2' (how state() reports a channel)."""
        m = re.search(r"(\d+)$", str(name).strip())
        return f"CH{m.group(1)}" if m and str(name).strip().upper().startswith("C") else str(name).strip().upper()

    # ── to be implemented by each brand ─────────────────────────
    def run(self):
        """Acquire continuously."""
        raise NotImplementedError

    def stop(self):
        raise NotImplementedError

    def arm_single(self):
        """Arm one acquisition (does not wait)."""
        raise NotImplementedError

    def is_running(self):
        """True while the scope is acquiring (Run, or a Single still waiting for its trigger)."""
        raise NotImplementedError

    def force_trigger(self):
        raise NotImplementedError

    def autoset(self):
        raise NotImplementedError

    def channel(self, ch, on=True, scale=None, position=None, offset=None, coupling=None, bandwidth=None,
                termination=None, probe=None, invert=None):
        """Set up one channel; only the arguments you give are changed.

            scale        V/div                      position   divisions from center
            offset       V                          coupling   "DC", "AC" (or "GND" where it exists)
            bandwidth    "full" or "20M"            termination 50 or 1e6 ohm (where the scope has 50 ohm)
            probe        attenuation, e.g. 10       invert     True / False
        """
        raise NotImplementedError

    def timebase(self, scale=None, position=None, record_length=None):
        """scale in s/div, position = trigger point in % of the screen from the left (50 = center),
        record_length in points (see RECORD_LENGTHS)."""
        raise NotImplementedError

    def trigger(self, source=None, level=None, slope=None, mode=None, coupling=None):
        """Edge trigger; only what you give is changed. source: channel number or "EXT" / "LINE";
        slope "rise" / "fall"; mode "auto" (free-runs without a trigger) or "normal"; level in V."""
        raise NotImplementedError

    def acquisition(self, mode="sample", averages=16):
        """mode "sample", "average" (with `averages`), "hires" or "peak"."""
        raise NotImplementedError

    def _measure(self, token, src1, src2):
        """One measurement with this scope's command; returns a float or None."""
        raise NotImplementedError

    def read_waveform(self, channel=1, points=None, fast=False):
        """(t, v) of one channel as numpy arrays in s and V, t = 0 at the trigger. points: at most
        this many points (None = all the scope gives); fast=True: 8-bit transfer, enough for a display."""
        raise NotImplementedError

    def screenshot(self, path="scope_screen.png"):
        """Save the scope screen as an image file on this computer; returns the path."""
        raise NotImplementedError

    def state(self):
        """Current settings: {"channels": {n: {on, scale, coupling, position}}, "hscale", "record",
        "trig_source", "trig_level", "trig_slope", "trig_mode", "acq_mode", "running"}."""
        raise NotImplementedError

    def trigger_source(self):
        """The trigger source as 'CH1' etc."""
        raise NotImplementedError

    # ── built on the above ──────────────────────────────────────
    def single(self, wait=True, timeout=20.0):
        """Arm one acquisition (Single). wait=True blocks until it has triggered and stopped."""
        self.arm_single()
        if wait:
            self.wait_stopped(timeout)

    def wait_stopped(self, timeout=20.0):
        """Wait until a Single acquisition has finished (TimeoutError if it never triggers)."""
        deadline = perf() + timeout
        time.sleep(0.05)
        while perf() < deadline:
            if not self.is_running():
                return
            time.sleep(0.05)
        raise TimeoutError("scope did not trigger (check the trigger level / mode, or call force_trigger())")

    def measure(self, kind="freq", channel=1, channel2=None):
        """One measurement (see the list at the top). phase (deg) and delay (s) go from `channel`
        to `channel2` (default 2), with the sign the scope reports. Returns a float, or None when
        the scope has no value (e.g. no full cycle on screen)."""
        key = meas_key(kind)
        token = self.MEAS.get(key)
        if token is None:
            raise InstrumentError(f"{self.model}: the '{key}' measurement is not available on this scope")
        src2 = self.src(channel2 if channel2 is not None else 2) if key in TWO_SOURCE else None
        with self.lock:
            return self._measure(token, self.src(channel), src2)

    def measure_all(self, channel=1, kinds=("freq", "pk2pk", "amplitude", "mean", "rms")):
        """Several measurements on one channel -> {kind: value}."""
        return {k: self.measure(k, channel) for k in kinds}

    @staticmethod
    def unit_of(kind):
        try:
            return UNITS[meas_key(kind)]
        except ValueError:
            return ""

    def trigger_level_50(self):
        """Set the trigger level to the middle of the signal (front-panel 'Set to 50%')."""
        src = self.trigger_source()
        hi, lo = self.measure("max", src), self.measure("min", src)
        if hi is None or lo is None:
            raise InstrumentError(f"no signal on {src} to set the trigger level from")
        self.trigger(source=src, level=0.5 * (hi + lo))

    def capture(self, channels=(1,), single=False, fast=False, points=None, timeout=20.0):
        """Read several channels from the same acquisition -> {channel: (t, v)}.
        single=True first arms one acquisition and waits for the trigger."""
        if isinstance(channels, (int, np.integer)):
            channels = (int(channels),)
        if single:
            self.single(wait=True, timeout=timeout)
        return {ch: self.read_waveform(ch, points=points, fast=fast) for ch in channels}

    @staticmethod
    def save_capture(path, waves, header=""):
        """capture() result -> CSV file."""
        return save_waveforms(path, waves, header)

    # ── helpers for the brand drivers ───────────────────────────
    def _num(self, cmd):
        return number(self.query(cmd))

    def hscale(self):
        """Present time scale in s/div (brands override with one query)."""
        return self.state()["hscale"]

    def _delay_for(self, position, scale=None):
        """Trigger position in % of the screen -> time from the trigger to the screen center (s)."""
        scale = scale if scale is not None else self.hscale()
        return (50.0 - float(position)) / 100.0 * 10 * scale

    @staticmethod
    def _save_image(path, data):
        """Write screenshot bytes; a BMP saved under a .png name gets a .bmp name instead."""
        if data[:2] == b"BM" and str(path).lower().endswith(".png"):
            path = str(path)[:-4] + ".bmp"
        elif not (data.startswith(b"\x89PNG") or data[:2] == b"BM" or data[:3] == b"\xff\xd8\xff"):
            raise InstrumentError("the scope did not return an image")
        with open(path, "wb") as f:
            f.write(data)
        return path
