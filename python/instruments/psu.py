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
# instruments/psu.py  —  DC power supplies
# ============================================================
"""Power supply interface. The common SCPI style (select a channel with INSTrument:NSELect, then
VOLTage / CURRent / MEASure) is implemented here; the brand files only change what differs
(output switching, channel names, Siglent's own syntax).

    psu = connect("psu")
    psu.set(5.0, current=0.1, channel=1)        # 5 V, 100 mA limit
    psu.output(True, 1)
    v, i = psu.measure_voltage(1), psu.measure_current(1)
    psu.set_voltage(3.3, channel=2)
    psu.all_off()

initialize() does not touch the outputs (reset=True sends *RST, which turns them off).
"""

import re
import time

from .core import Instrument, number


class PowerSupply(Instrument):
    """DC power supply. Outputs are numbered from 1 (CH1, CH2, ...)."""

    kind = "psu"
    CHANNEL_RULES = ()                  # (regex on the model, number of outputs), first match wins
    SETTLE = 0.0                        # pause after each command (s), for slow supplies

    @classmethod
    def channels_for(cls, model):
        for pattern, n in cls.CHANNEL_RULES:
            if re.search(pattern, model):
                return n
        return 1

    def _ch(self, channel):
        ch = int(channel)
        if not 1 <= ch <= self.channels:
            raise ValueError(f"{self.model} has {self.channels} output(s); got channel {ch}")
        return ch

    def write(self, cmd):
        super().write(cmd)
        if self.SETTLE:
            time.sleep(self.SETTLE)

    def select(self, channel):
        """Make `channel` the one the next VOLTage / CURRent / MEASure commands act on."""
        if self.channels > 1:
            self.write(f"INSTrument:NSELect {self._ch(channel)}")

    # ── settings ────────────────────────────────────────────────
    def set_voltage(self, volts, channel=1):
        with self.lock:
            self.select(channel)
            self.write(f"VOLTage {float(volts):.6g}")

    def set_current(self, amps, channel=1):
        """Current limit in A."""
        with self.lock:
            self.select(channel)
            self.write(f"CURRent {float(amps):.6g}")

    def set(self, volts, current=None, channel=1, on=None):
        """Voltage (and current limit) of one output; on=True / False also switches it."""
        self.set_voltage(volts, channel)
        if current is not None:
            self.set_current(current, channel)
        self.check("set")
        if on is not None:
            self.output(on, channel)

    def output(self, on=True, channel=1):
        """Switch one output on or off; returns the state the supply reports."""
        with self.lock:
            self.select(channel)
            self.write(f"OUTPut {'ON' if on else 'OFF'}")
            return self.query("OUTPut?").upper() in ("1", "ON")

    def all_off(self):
        for ch in range(1, self.channels + 1):
            self.output(False, ch)

    # ── readings ────────────────────────────────────────────────
    def measure_voltage(self, channel=1):
        """Voltage at the output terminals in V."""
        with self.lock:
            self.select(channel)
            return number(self.query("MEASure:VOLTage?"))

    def measure_current(self, channel=1):
        """Output current in A."""
        with self.lock:
            self.select(channel)
            return number(self.query("MEASure:CURRent?"))

    def measure_power(self, channel=1):
        v, i = self.measure_voltage(channel), self.measure_current(channel)
        return None if v is None or i is None else v * i

    def settings(self, channel=1):
        """(voltage setting, current limit) of one output."""
        with self.lock:
            self.select(channel)
            return number(self.query("VOLTage?")), number(self.query("CURRent?"))

    def is_on(self, channel=1):
        with self.lock:
            self.select(channel)
            return self.query("OUTPut?").upper() in ("1", "ON")

    def state(self, channel=1):
        """{voltage, current (settings), output, v_meas, i_meas} of one output."""
        v_set, i_set = self.settings(channel)
        return dict(voltage=v_set, current=i_set, output=self.is_on(channel),
                    v_meas=self.measure_voltage(channel), i_meas=self.measure_current(channel))
