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
# instruments/dmm.py  —  digital multimeters
# ============================================================
"""Multimeter interface. Most bench meters speak the same SCPI (CONFigure / READ?), so one
driver covers Keysight / Agilent 34401A, 34410A/11A, 34460A/61A/65A/70A, EDU34450A, Keithley
2000/2001/2010/2100/2110, Siglent SDM3045X/3055/3065X, Tektronix DMM4040/4050 and Fluke
8845A/8846A. The Keithley DMM6500 / DAQ6510 / DMM7510 have their own driver in keithley.py.

    dmm = connect("dmm")
    v = dmm.measure_vdc()                       # one DC voltage reading, auto range
    v = dmm.measure_vdc(range=10, nplc=10)      # 10 V range, 10 power-line cycles (quieter)
    r = dmm.measure_resistance(four_wire=True)
    dmm.configure("vdc", range="AUTO", nplc=1)  # then read() as often as you like
    x = dmm.read_many(100)                      # numpy array
    mean, std = dmm.average(50)
"""

import time

import numpy as np

from .core import Instrument, number, register
from .units import parse_si

# short name -> GUI label
FUNCTION_NAMES = {"vdc": "DC voltage", "dcv": "DC voltage", "volt": "DC voltage", "voltage": "DC voltage",
                  "vac": "AC voltage", "acv": "AC voltage",
                  "idc": "DC current", "dci": "DC current", "curr": "DC current", "current": "DC current",
                  "iac": "AC current", "aci": "AC current",
                  "r": "Resistance 2W", "res": "Resistance 2W", "r2w": "Resistance 2W", "ohm": "Resistance 2W",
                  "r4w": "Resistance 4W", "fres": "Resistance 4W",
                  "freq": "Frequency", "frequency": "Frequency"}


def _short(func):
    """'VOLTage:DC' / '"VOLTAGE:DC"' -> 'VOLT:DC'; 'FREQuency:VOLTage' -> 'FREQ:VOLT'."""
    f = str(func).strip().strip('"').upper()
    for long, short in (("FRESISTANCE", "FRES"), ("RESISTANCE", "RES"), ("VOLTAGE", "VOLT"),
                        ("CURRENT", "CURR"), ("FREQUENCY", "FREQ")):
        f = f.replace(long, short)
    return f


@register
class Multimeter(Instrument):
    """Digital multimeter with the common SCPI command set."""

    kind = "dmm"
    MAKER = r"KEYSIGHT|AGILENT|HEWLETT|^HP|KEITHLEY|SIGLENT|TEKTRONIX|FLUKE"
    MODELS = r"^(344\d\d|EDU344|U3606|2000|2001|2002|2010|2100|2110|SDM30|DMM40[2-5]0|884[56])"
    ERROR_QUERY = "SYSTem:ERRor?"
    # label: (function, subsystem for range / NPLC (None: no range), unit, NPLC applies, typical ranges)
    FUNCS = {
        "DC voltage": ("VOLTage:DC", "VOLTage:DC", "V", True, ("0.1", "1", "10", "100", "1000")),
        "AC voltage": ("VOLTage:AC", "VOLTage:AC", "V", False, ("0.1", "1", "10", "100", "750")),
        "DC current": ("CURRent:DC", "CURRent:DC", "A", True, ("10e-3", "100e-3", "1", "3")),
        "AC current": ("CURRent:AC", "CURRent:AC", "A", False, ("10e-3", "100e-3", "1", "3")),
        "Resistance 2W": ("RESistance", "RESistance", "Ω", True,
                          ("100", "1e3", "10e3", "100e3", "1e6", "10e6", "100e6")),
        "Resistance 4W": ("FRESistance", "FRESistance", "Ω", True, ("100", "1e3", "10e3", "100e3", "1e6")),
        "Frequency": ("FREQuency", None, "Hz", False, ()),
    }

    def initialize(self, reset=False):
        super().initialize(reset)
        self._cfg = None
        return self

    def label(self, function):
        """'vdc' / 'DC voltage' / 'VOLT:DC' / '"VOLTAGE:DC"' -> 'DC voltage'."""
        if function in self.FUNCS:
            return function
        f = str(function).strip()
        if f.lower() in FUNCTION_NAMES:
            return FUNCTION_NAMES[f.lower()]
        short = _short(f)
        for lab, (func, *_rest) in self.FUNCS.items():
            if short == _short(func) or short + ":DC" == _short(func):
                return lab
        raise ValueError(f"unknown function {function!r}; use one of {sorted(FUNCTION_NAMES)}")

    def _select(self, func):
        """Switch the meter to `func` (e.g. 'VOLTage:DC')."""
        self.write(f"CONFigure:{func}")

    def configure(self, function="vdc", range="AUTO", nplc=None):
        """Choose what to measure. function: vdc, vac, idc, iac, r2w, r4w, freq (or the GUI labels);
        range: "AUTO" or the full-scale value (e.g. 10 or "10"); nplc: integration time in
        power-line cycles (0.02 fast ... 10 quiet; DC and resistance only)."""
        lab = self.label(function)
        func, sub, _unit, has_nplc, _ = self.FUNCS[lab]
        with self.lock:
            self._select(func)
            if sub:
                if str(range).upper() == "AUTO":
                    self.write(f"SENSe:{sub}:RANGe:AUTO ON")
                else:
                    self.write(f"SENSe:{sub}:RANGe {parse_si(range):.6g}")
                if has_nplc and nplc not in (None, ""):
                    self.write(f"SENSe:{sub}:NPLCycles {float(nplc):.4g}")
            self.check(f"configure {lab}")
        self._cfg = (lab, str(range).upper(), nplc)

    def read(self):
        """One reading with the present function (None if the meter reports overflow)."""
        return number(self.query("READ?"))

    def _measure(self, function, range, nplc):
        lab = self.label(function)
        if getattr(self, "_cfg", None) != (lab, str(range).upper(), nplc):
            self.configure(lab, range, nplc)
        return self.read()

    def measure_vdc(self, range="AUTO", nplc=None):
        """DC voltage in V."""
        return self._measure("vdc", range, nplc)

    def measure_vac(self, range="AUTO"):
        """AC voltage (true RMS) in V."""
        return self._measure("vac", range, None)

    def measure_idc(self, range="AUTO", nplc=None):
        """DC current in A (use the current terminals)."""
        return self._measure("idc", range, nplc)

    def measure_iac(self, range="AUTO"):
        return self._measure("iac", range, None)

    def measure_resistance(self, four_wire=False, range="AUTO", nplc=None):
        """Resistance in ohm (2-wire, or 4-wire with four_wire=True)."""
        return self._measure("r4w" if four_wire else "r2w", range, nplc)

    def measure_frequency(self):
        """Frequency of an AC voltage in Hz."""
        return self._measure("freq", "AUTO", None)

    def read_many(self, n, interval=0.0):
        """n readings with the present function -> numpy array (NaN for overflow)."""
        out = np.empty(int(n))
        for i in range(int(n)):
            v = self.read()
            out[i] = np.nan if v is None else v
            if interval:
                time.sleep(interval)
        return out

    def average(self, n=10):
        """(mean, standard deviation) of n readings."""
        x = self.read_many(n)
        return float(np.nanmean(x)), float(np.nanstd(x))

    def unit(self):
        lab = (getattr(self, "_cfg", None) or ("DC voltage",))[0]
        return self.FUNCS[lab][2]

    def terminals(self):
        """'front' or 'rear' (Keysight 3446x / 3447x / 3441x and Keithley DMM6500 / DAQ6510 / DMM7510)."""
        if not self.model.startswith(("3446", "3447", "3441", "DMM65", "DAQ65", "DMM75")):
            return "?"
        return {"FRON": "front", "REAR": "rear"}.get(self.query("ROUTe:TERMinals?").upper()[:4], "?")

    def function(self):
        """The present function as a GUI label."""
        return self.label(self.query("SENSe:FUNCtion?").strip('"').upper())

    def state(self):
        st = {"function": "DC voltage", "terminals": "?"}
        for key, fn in (("function", self.function), ("terminals", self.terminals)):
            try:
                st[key] = fn()
            except Exception:
                pass
        self.errors()                                  # drain anything an unsupported query left behind
        return st
