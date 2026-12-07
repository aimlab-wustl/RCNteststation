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
# instruments/afg.py  —  what every function generator can do
# ============================================================
"""Function generator interface shared by all brands (tektronix.py, keysight.py, rigol.py,
siglent.py fill in the commands). Amplitudes are peak-to-peak volts (Vpp) into the load you
set. initialize() sets the load to High Z, so 1 Vpp asked is 1 Vpp at a scope or a
high-impedance input; use load=50 if you drive a 50 ohm termination.

    afg = connect("afg")                        # opened and initialized: outputs off, High Z
    afg.sine(1e3, vpp=1.0)                      # 1 kHz, 1 Vpp, 0 V offset, output on
    afg.square(10e3, vpp=2.0, offset=1.0, duty=25)
    afg.ramp(500, vpp=1.0, symmetry=20)
    afg.pulse(1e3, vpp=3.3, offset=1.65, width=50e-6)
    afg.sine(1e3, 1.0, cycles=5)                # one burst of 5 cycles
    afg.sine(1e3, 1.0, cycles=5, interval=0.01) # 5 cycles every 10 ms
    afg.sine(1e3, 1.0, duration=2.0)            # on for 2 s, then off
    afg.arbitrary(my_samples, frequency=100, vpp=2.0)
    afg.sweep(100, 10e3, time=1.0)              # 100 Hz -> 10 kHz in 1 s, repeating
    afg.output(False)
"""

import math
import time

import numpy as np

from .core import Instrument, InstrumentError

SHAPE_NAMES = ("sine", "square", "ramp", "pulse", "noise", "dc", "arb")


def is_highz(load):
    """"highz" / "High Z" / inf / None -> True; 50 -> False."""
    if load is None:
        return True
    if isinstance(load, str):
        return load.replace(" ", "").upper() in ("HIGHZ", "HIZ", "INF", "INFINITY", "HZ")
    return math.isinf(float(load))


class FunctionGenerator(Instrument):
    """Function / arbitrary waveform generator. Channels are numbered from 1. Brand drivers
    implement the commands; the waveform functions below are the same for all of them."""

    kind = "afg"
    SHAPES = ("Sine", "Square", "Ramp", "Pulse", "DC", "Noise")     # choices for a GUI
    ARB_POINTS = (8, 16384)                                         # points per arbitrary period

    @classmethod
    def channels_for(cls, model):
        base = model.rstrip("ABCDEFGHIJKLMNOPQRSTUVWXYZ-+")
        return 2 if base[-1:] == "2" else 1

    # ── to be implemented by each brand ─────────────────────────
    def _function(self, ch, shape):
        """Select the waveform: shape is one of SHAPE_NAMES."""
        raise NotImplementedError

    def _shape_params(self, ch, shape, symmetry=None, duty=None, width=None, rise=None, fall=None):
        """Ramp symmetry (%), square / pulse duty (%), pulse width and edge times (s)."""
        raise NotImplementedError

    def _arb(self, ch, samples, frequency):
        """Load one period of samples (floats in -1..+1), play it, repeated at `frequency` Hz."""
        raise NotImplementedError

    def _amplitude(self, ch):
        """Present amplitude in Vpp."""
        raise NotImplementedError

    def _plain(self, ch):
        """Burst and sweep off: a plain continuous waveform."""
        raise NotImplementedError

    def set_frequency(self, frequency, channel=1):
        raise NotImplementedError

    def set_amplitude(self, vpp, channel=1):
        raise NotImplementedError

    def set_offset(self, offset, channel=1):
        raise NotImplementedError

    def set_high_low(self, high, low, channel=1):
        """Set the levels directly instead of amplitude / offset."""
        self.set_amplitude(abs(high - low), channel)
        self.set_offset(0.5 * (high + low), channel)

    def set_phase(self, degrees, channel=1):
        raise NotImplementedError

    def set_load(self, load, channel=1):
        """load: "highz" / float("inf") for a high-impedance input, or ohms (50 = 50 ohm termination)."""
        raise NotImplementedError

    def set_polarity(self, inverted=False, channel=1):
        raise NotImplementedError

    def output(self, on=True, channel=1):
        """Output on or off; returns the state the generator reports."""
        raise NotImplementedError

    def burst(self, cycles, channel=1, interval=None, external=False, delay=None):
        """Burst mode: each trigger plays `cycles` cycles ("inf" for endless).
        interval=T: one burst every T seconds (internal timer). external=True: wait for the
        trigger input. Otherwise each burst waits for trigger()."""
        raise NotImplementedError

    def burst_off(self, channel=1):
        self._plain(self._ch(channel))

    def trigger(self, channel=1):
        """Software trigger: starts one burst (or one manual sweep)."""
        self.write("*TRG")

    def sweep(self, start, stop, time, channel=1, spacing="linear", manual=False):
        """Frequency sweep of the present waveform from `start` to `stop` Hz in `time` s, repeating;
        spacing "linear" or "log". manual=True: one sweep per trigger()."""
        raise NotImplementedError

    def sweep_off(self, channel=1):
        self._plain(self._ch(channel))

    def state(self, channel=1):
        """Settings of one channel: {shape (one of SHAPES or "Arbitrary"), freq, vpp, offset, load
        (math.inf = High Z), output, symmetry, duty}."""
        raise NotImplementedError

    def check_limits(self, vpp, offset, load):
        """A message if vpp / offset are outside the model's range for this load, else None
        (drivers that know their model's limits override this)."""
        return None

    # ── built on the above ──────────────────────────────────────
    def initialize(self, reset=False, outputs_off=True, load="highz"):
        """*CLS (and *RST if reset), then for every channel: outputs_off=True turns the output
        off; load="highz" (or ohms, or None to leave it) sets the load the amplitude refers to."""
        super().initialize(reset)
        for ch in range(1, self.channels + 1):
            if load is not None:
                self.set_load(load, ch)
            if outputs_off:
                self.output(False, ch)
        self.check("initialize")
        return self

    def sine(self, frequency, vpp, offset=0.0, channel=1, phase=None, load=None, on=True,
             cycles=None, interval=None, duration=None):
        """Sine wave. frequency Hz, vpp peak-to-peak V, offset V, phase in degrees.
        Length: cycles=N plays N cycles (once, or every `interval` s); duration=T plays T seconds
        and turns the output off again. Without either the output stays on."""
        self._wave("sine", channel, frequency, vpp, offset, phase, load, {}, on, cycles, interval, duration)

    def square(self, frequency, vpp, offset=0.0, duty=None, channel=1, phase=None, load=None, on=True,
               cycles=None, interval=None, duration=None):
        """Square wave (duty in %, 50 if not given; some models only allow 50, use pulse() then)."""
        self._wave("square", channel, frequency, vpp, offset, phase, load, dict(duty=duty), on, cycles,
                   interval, duration)

    def ramp(self, frequency, vpp, offset=0.0, symmetry=50.0, channel=1, phase=None, load=None, on=True,
             cycles=None, interval=None, duration=None):
        """Ramp; symmetry = % of the period spent rising (100 = sawtooth up, 50 = triangle)."""
        self._wave("ramp", channel, frequency, vpp, offset, phase, load, dict(symmetry=symmetry), on, cycles,
                   interval, duration)

    def triangle(self, frequency, vpp, offset=0.0, channel=1, **kw):
        """Triangle = ramp with 50 % symmetry."""
        self.ramp(frequency, vpp, offset, symmetry=50.0, channel=channel, **kw)

    def pulse(self, frequency, vpp, offset=0.0, duty=None, width=None, rise=None, fall=None, channel=1,
              load=None, on=True, cycles=None, interval=None, duration=None):
        """Pulse train. Give duty (%) or width (s); rise / fall are the edge times in s.
        The pulse goes from offset - vpp/2 to offset + vpp/2 (e.g. 0-3.3 V: vpp=3.3, offset=1.65)."""
        self._wave("pulse", channel, frequency, vpp, offset, None, load,
                   dict(duty=duty, width=width, rise=rise, fall=fall), on, cycles, interval, duration)

    def noise(self, vpp, offset=0.0, channel=1, load=None, on=True, duration=None):
        """Noise of the given peak-to-peak level."""
        self._wave("noise", channel, None, vpp, offset, None, load, {}, on, None, None, duration)

    def dc(self, level, channel=1, load=None, on=True):
        """Constant voltage `level` (V)."""
        ch = self._ch(channel)
        if load is not None:
            self.set_load(load, ch)
        with self.lock:
            self._plain(ch)
            self._function(ch, "dc")
            self.set_offset(level, ch)
            self.check("dc")
        if on:
            self.output(True, ch)

    def arbitrary(self, samples, frequency, vpp, offset=0.0, channel=1, normalize=True, load=None, on=True,
                  cycles=None, interval=None, duration=None):
        """Play your own waveform: `samples` is one period, repeated at `frequency` Hz.
        normalize=True maps the lowest sample to offset - vpp/2 and the highest to offset + vpp/2;
        normalize=False expects samples in -1..+1 and keeps their scale."""
        x = np.asarray(samples, dtype=float).ravel()
        lo_n, hi_n = self.ARB_POINTS
        if not lo_n <= x.size <= hi_n:
            raise ValueError(f"{self.model}: an arbitrary waveform needs {lo_n} to {hi_n} points, got {x.size}")
        if normalize:
            lo, hi = float(x.min()), float(x.max())
            x = np.zeros(x.size) if hi == lo else 2.0 * (x - lo) / (hi - lo) - 1.0
        x = np.clip(x, -1.0, 1.0)
        self._wave("arb", channel, frequency, vpp, offset, None, load, dict(samples=x), on, cycles, interval,
                   duration)

    def continuous(self, channel=1):
        """Back to a plain continuous waveform: burst and sweep off."""
        self._plain(self._ch(channel))
        self.check("continuous")

    def all_off(self):
        for ch in range(1, self.channels + 1):
            self.output(False, ch)

    def apply(self, ch, shape, freq, vpp, offset, load, symmetry=50.0, duty=50.0):
        """Set one channel from GUI fields (shape is one of SHAPES); the output state is not changed."""
        s = str(shape).lower()
        problem = self.check_limits(vpp if s != "dc" else 0.02, offset, math.inf if is_highz(load) else load)
        if problem:
            raise ValueError(problem)
        self.set_load(load, ch)
        if s == "dc":
            self.dc(offset, ch, on=False)
        else:
            params = dict(symmetry=symmetry) if s == "ramp" else dict(duty=duty) if s == "pulse" else {}
            self._wave(s, ch, None if s == "noise" else freq, vpp, offset, None, None, params, False, None, None,
                       None)

    # ── internals ───────────────────────────────────────────────
    def _ch(self, channel):
        ch = int(channel)
        if not 1 <= ch <= self.channels:
            raise ValueError(f"{self.model} has {self.channels} channel(s); got channel {ch}")
        return ch

    def _levels(self, ch, vpp, offset):
        """Set amplitude and offset in the order that keeps both inside the limits at every step."""
        if vpp > self._amplitude(ch):
            self.set_offset(offset, ch)
            self.set_amplitude(vpp, ch)
        else:
            self.set_amplitude(vpp, ch)
            self.set_offset(offset, ch)

    def _precheck(self, ch, vpp, offset):
        """Raise ValueError before anything changes if vpp / offset cannot work (drivers that know
        their limits override this)."""

    def _wave(self, shape, channel, frequency, vpp, offset, phase, load, params, on, cycles, interval, duration):
        ch = self._ch(channel)
        if load is not None:
            self.set_load(load, ch)
        self._precheck(ch, float(vpp), float(offset))
        with self.lock:
            self._plain(ch)
            if shape == "arb":
                self._arb(ch, params.pop("samples"), float(frequency))
            else:
                self._function(ch, shape)
                if frequency is not None:
                    self.set_frequency(frequency, ch)
            if any(v is not None for v in params.values()):
                self._shape_params(ch, shape, **params)
            self._levels(ch, float(vpp), float(offset))
            if phase is not None:
                self.set_phase(phase, ch)
            errs = self.errors()
        if errs:
            raise InstrumentError(f"{self.model}: {'; '.join(errs)}")
        self._start(ch, on, cycles, interval, duration)

    def _start(self, ch, on, cycles, interval, duration):
        if cycles is not None:
            self.burst(cycles, ch, interval=interval)
        if on or cycles is not None or duration:
            self.output(True, ch)
        if cycles is not None and interval is None:
            time.sleep(0.01)
            self.trigger(ch)                                    # one burst now
        if duration:
            time.sleep(duration)
            self.output(False, ch)
