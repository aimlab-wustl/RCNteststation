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
# instruments/keithley.py  —  Keithley meters, SourceMeters, supplies
# ============================================================
"""Keithley drivers. The 2000 / 2001 / 2010 / 2100 / 2110 meters use the common SCPI driver in dmm.py.

    KeithleyDMM   DMM6500, DAQ6510, DMM7510 / 7512 (SCPI command set; SENSe:FUNCtion)
    KeithleySMU   2450, 2460, 2461, 2470 (SCPI command set; as in hardware/tia.py and OPA_psrr.py)
    Keithley2400  2400, 2401, 2410, 2420, 2425, 2430, 2440 (older SCPI: PROTection, FORMat:ELEMents)
    KeithleyPSU   2220, 2230, 2231A (INSTrument:NSELect + CHANnel:OUTPut)

The DMM6500 / DAQ6510 / 2450 families use the SCPI command set by default. If one was switched
to TSP, set it back to SCPI on the front panel (Menu > System > Settings > Command Set) and
power-cycle. The 2600B SourceMeters only speak TSP and are not covered.
"""

from .core import InstrumentError, number, register
from .dmm import Multimeter
from .psu import PowerSupply
from .smu import SMU

KEITHLEY = r"KEITHLEY"


def _check_scpi(inst):
    try:
        lang = inst.query("*LANG?").upper()
    except Exception:
        lang = "SCPI"
    if "TSP" in lang:
        raise InstrumentError(f"the {inst.model} is in the TSP command set; switch it to SCPI "
                              "(Menu > System > Settings > Command Set) and power-cycle")


@register
class KeithleyDMM(Multimeter):
    """DMM6500 / DAQ6510 / DMM7510: the function is chosen with SENSe:FUNCtion."""

    MAKER = KEITHLEY
    MODELS = r"^(DAQ6510|DMM6500|DMM7510|DMM7512)"
    ERROR_QUERY = ":SYSTem:ERRor?"
    FUNCS = dict(Multimeter.FUNCS)
    FUNCS.update({
        "DC current": ("CURRent:DC", "CURRent:DC", "A", True, ("10e-6", "100e-6", "1e-3", "10e-3", "100e-3", "1", "3")),
        "AC current": ("CURRent:AC", "CURRent:AC", "A", False, ("100e-6", "1e-3", "10e-3", "100e-3", "1", "3")),
        "Resistance 2W": ("RESistance", "RESistance", "Ω", True,
                          ("10", "100", "1e3", "10e3", "100e3", "1e6", "10e6", "100e6")),
        "Resistance 4W": ("FRESistance", "FRESistance", "Ω", True, ("1", "10", "100", "1e3", "10e3", "100e3", "1e6")),
        "Frequency": ("FREQuency:VOLTage", None, "Hz", False, ()),
    })

    def initialize(self, reset=False):
        _check_scpi(self)
        return super().initialize(reset)

    def _select(self, func):
        self.write(f':SENSe:FUNCtion "{func}"')

    def read(self):
        return number(self.query(":READ?"))


@register
class KeithleySMU(SMU):
    """2450 / 2460 / 2461 / 2470 SourceMeter."""

    MAKER = KEITHLEY
    MODELS = r"^(2450|2460|2461|2470)"
    ERROR_QUERY = ":SYSTem:ERRor?"

    def initialize(self, reset=False):
        """Check the SCPI command set, *CLS (and *RST if reset). The output is turned off."""
        _check_scpi(self)
        super().initialize(reset)
        self.write(":OUTPut:STATe OFF")
        self._src = None
        return self

    def source_voltage(self, volts, current_limit=0.01, nplc=None, output=True):
        with self.lock:
            self.write(":SOURce:FUNCtion VOLTage")
            self.write(f":SOURce:VOLTage:ILIMit {float(current_limit):.6g}")
            self.write(':SENSe:FUNCtion "CURRent"')
            self.write(":SENSe:CURRent:RANGe:AUTO ON")
            if nplc:
                self.write(f":SENSe:CURRent:NPLCycles {float(nplc):.4g}")
            self.write(f":SOURce:VOLTage {float(volts):.6g}")
            self.check("source voltage")
        self._src = "VOLT"
        if output:
            self.output(True)

    def source_current(self, amps, voltage_limit=5.0, nplc=None, output=True):
        with self.lock:
            self.write(":SOURce:FUNCtion CURRent")
            self.write(f":SOURce:CURRent:VLIMit {float(voltage_limit):.6g}")
            self.write(':SENSe:FUNCtion "VOLTage"')
            self.write(":SENSe:VOLTage:RANGe:AUTO ON")
            if nplc:
                self.write(f":SENSe:VOLTage:NPLCycles {float(nplc):.4g}")
            self.write(f":SOURce:CURRent {float(amps):.6g}")
            self.check("source current")
        self._src = "CURR"
        if output:
            self.output(True)

    def _source_kind(self):
        return getattr(self, "_src", None) or self.query(":SOURce:FUNCtion?").upper()[:4]

    def set_level(self, value):
        self.write(f":SOURce:{'VOLTage' if self._source_kind().startswith('VOLT') else 'CURRent'} {float(value):.6g}")

    def read(self):
        return number(self.query(":READ?"))

    def measure_current(self):
        self.write(':SENSe:FUNCtion "CURRent"')
        return self.read()

    def measure_voltage(self):
        self.write(':SENSe:FUNCtion "VOLTage"')
        return self.read()

    def output(self, on=True):
        self.write(f":OUTPut:STATe {'ON' if on else 'OFF'}")
        return self.query(":OUTPut:STATe?") in ("1", "ON")

    def state(self):
        return dict(source=self.query(":SOURce:FUNCtion?").upper(), sense=self.query(":SENSe:FUNCtion?").strip('"'),
                    output=self.query(":OUTPut:STATe?") in ("1", "ON"))


@register
class Keithley2400(KeithleySMU):
    """2400-series SourceMeter (compliance with :SENSe:...:PROTection, one reading element)."""

    MODELS = r"^24[0-4]\d"

    def initialize(self, reset=False):
        SMU.initialize(self, reset)                         # no *LANG? on these
        self.write(":OUTPut OFF")
        self._src = None
        return self

    def _setup(self, src, meas, level, limit, nplc):
        with self.lock:
            self.write(f":SOURce:FUNCtion {src}")
            self.write(f":SOURce:{src}:MODE FIXed")
            self.write(f':SENSe:FUNCtion "{meas}"')
            self.write(f":SENSe:{meas}:PROTection {float(limit):.6g}")
            self.write(f":SENSe:{meas}:RANGe:AUTO ON")
            if nplc:
                self.write(f":SENSe:{meas}:NPLCycles {float(nplc):.4g}")
            self.write(f":FORMat:ELEMents {meas}")
            self.write(f":SOURce:{src}:LEVel {float(level):.6g}")
            self.check(f"source {src.lower()}")
        self._src = src[:4]

    def source_voltage(self, volts, current_limit=0.01, nplc=None, output=True):
        self._setup("VOLTage", "CURRent", volts, current_limit, nplc)
        if output:
            self.output(True)

    def source_current(self, amps, voltage_limit=5.0, nplc=None, output=True):
        self._setup("CURRent", "VOLTage", amps, voltage_limit, nplc)
        if output:
            self.output(True)

    def set_level(self, value):
        kind = "VOLTage" if self._source_kind().startswith("VOLT") else "CURRent"
        self.write(f":SOURce:{kind}:LEVel {float(value):.6g}")

    def measure_current(self):
        self.write(":FORMat:ELEMents CURRent")
        return self.read()

    def measure_voltage(self):
        self.write(":FORMat:ELEMents VOLTage")
        return self.read()

    def output(self, on=True):
        self.write(f":OUTPut {'ON' if on else 'OFF'}")
        return self.query(":OUTPut?") in ("1", "ON")

    def state(self):
        return dict(source=self.query(":SOURce:FUNCtion?").upper(), sense=self.query(":SENSe:FUNCtion?").strip('"'),
                    output=self.query(":OUTPut?") in ("1", "ON"))


@register
class KeithleyPSU(PowerSupply):
    """2220 (2 outputs), 2230 / 2231A (3 outputs). SYSTem:REMote is needed before they accept settings."""

    MAKER = KEITHLEY
    MODELS = r"^22(20|30|31)"
    CHANNEL_RULES = ((r"^22(30|31)", 3), (r"^2220", 2))

    def initialize(self, reset=False):
        self.write("SYSTem:REMote")
        return super().initialize(reset)

    def output(self, on=True, channel=1):
        with self.lock:
            self.select(channel)
            self.write(f"CHANnel:OUTPut {'ON' if on else 'OFF'}")
            return self.query("CHANnel:OUTPut?").upper() in ("1", "ON")

    def is_on(self, channel=1):
        with self.lock:
            self.select(channel)
            return self.query("CHANnel:OUTPut?").upper() in ("1", "ON")
