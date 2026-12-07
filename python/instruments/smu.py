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
# instruments/smu.py  —  source-measure units
# ============================================================
"""SourceMeter (SMU) interface; the Keithley drivers are in keithley.py.

    smu = connect("smu")
    smu.source_voltage(1.0, current_limit=10e-3)    # 1 V, 10 mA limit, measures current, output on
    i = smu.read()                                  # A
    smu.set_level(2.0)                              # change the voltage
    smu.source_current(1e-6, voltage_limit=5)       # 1 uA, measures voltage
    v, i = smu.iv_sweep(np.linspace(0, 1, 21), current_limit=1e-3)
    smu.output(False)
"""

import time

import numpy as np

from .core import Instrument


class SMU(Instrument):
    kind = "smu"

    # ── to be implemented by each driver ────────────────────────
    def source_voltage(self, volts, current_limit=0.01, nplc=None, output=True):
        """Source a voltage, measure current (auto range). current_limit in A."""
        raise NotImplementedError

    def source_current(self, amps, voltage_limit=5.0, nplc=None, output=True):
        """Source a current, measure voltage (auto range). voltage_limit in V."""
        raise NotImplementedError

    def set_level(self, value):
        """Change the source level (V or A, whatever source_voltage / source_current chose)."""
        raise NotImplementedError

    def read(self):
        """One reading of the measured quantity (A when sourcing voltage, V when sourcing current)."""
        raise NotImplementedError

    def output(self, on=True):
        """Output on or off; returns the state the SMU reports."""
        raise NotImplementedError

    def state(self):
        raise NotImplementedError

    # ── built on the above ──────────────────────────────────────
    def iv_sweep(self, voltages, current_limit=0.01, settle=0.05):
        """Step the voltage through `voltages`, read the current at each -> (v, i) numpy arrays.
        The output is turned off at the end."""
        volts = np.asarray(voltages, dtype=float)
        amps = np.empty_like(volts)
        self.source_voltage(float(volts[0]), current_limit=current_limit)
        try:
            for k, v in enumerate(volts):
                self.set_level(v)
                time.sleep(settle)
                r = self.read()
                amps[k] = np.nan if r is None else r
        finally:
            self.output(False)
        return volts, amps
