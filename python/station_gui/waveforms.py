# Project: Automated Analog and Neuromorphic Integrated Circuits Test Station
# Author: Kaiyuan (Sam) Kang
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
"""Software-timed stimulus shapes for DAC / NI AO channels.

The DAC80508 is written over USB one value at a time, so every shape here is
evaluated by the backend at its update rate (default 20 Hz) and written as a
new DC level. That is fine for slow signals (periods of a second or more);
it is not a function generator.
"""

import math
from dataclasses import dataclass, replace

MODES = ("DC", "Sine", "Square", "Triangle", "Ramp", "Steps")


@dataclass
class WaveSpec:
    mode: str = "DC"
    level: float = 0.0          # DC level (V)
    low: float = 0.0            # Sine / Square / Triangle / Ramp (V)
    high: float = 1.0
    period: float = 4.0         # s
    duty: float = 50.0          # % high time (Square)
    steps: tuple = (0.0, 1.0, 2.0, 1.0)   # Steps: list of levels (V)
    dwell: float = 2.0          # s per step
    repeat: bool = True         # Steps: loop, or stop on the last level
    t_start: float = 0.0        # perf_counter() time the shape was applied

    def restarted(self, now: float) -> "WaveSpec":
        return replace(self, t_start=now)

    def value(self, now: float) -> float:
        """Output voltage at perf_counter() time `now`."""
        if self.mode == "DC":
            return self.level
        t = max(0.0, now - self.t_start)
        if self.mode == "Steps":
            n = len(self.steps)
            if n == 0:
                return 0.0
            k = int(t // max(self.dwell, 1e-3))
            k = k % n if self.repeat else min(k, n - 1)
            return self.steps[k]
        ph = (t / max(self.period, 1e-3)) % 1.0
        span = self.high - self.low
        if self.mode == "Sine":          # starts at Low, smooth
            return self.low + span * (0.5 - 0.5 * math.cos(2 * math.pi * ph))
        if self.mode == "Square":        # starts High for duty% of the period
            return self.high if ph < self.duty / 100.0 else self.low
        if self.mode == "Triangle":      # Low -> High -> Low
            return self.low + span * (2 * ph if ph < 0.5 else 2 - 2 * ph)
        if self.mode == "Ramp":          # Low -> High, then jump back
            return self.low + span * ph
        raise ValueError(f"unknown mode {self.mode!r}")

    def extent(self) -> tuple:
        """(min, max) voltage the shape can produce."""
        if self.mode == "DC":
            return self.level, self.level
        if self.mode == "Steps":
            return (min(self.steps), max(self.steps)) if self.steps else (0.0, 0.0)
        return min(self.low, self.high), max(self.low, self.high)

    def is_static(self) -> bool:
        return self.mode == "DC"

    def describe(self) -> str:
        if self.mode == "DC":
            return f"DC {self.level:.4f} V"
        if self.mode == "Steps":
            vals = ", ".join(f"{v:g}" for v in self.steps)
            return f"Steps [{vals}] V, {self.dwell:g} s each" + (", repeating" if self.repeat else "")
        extra = f", duty {self.duty:g}%" if self.mode == "Square" else ""
        return f"{self.mode} {self.low:g}-{self.high:g} V, period {self.period:g} s{extra}"


def parse_steps(text: str) -> tuple:
    """'0, 1, 2.5 3' -> (0.0, 1.0, 2.5, 3.0)"""
    parts = text.replace(";", ",").replace(" ", ",").split(",")
    vals = tuple(float(p) for p in parts if p.strip())
    if not vals:
        raise ValueError("enter at least one step voltage")
    return vals
