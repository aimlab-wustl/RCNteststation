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
# instruments/keysight.py  —  Keysight / Agilent oscilloscopes, generators, supplies
# ============================================================
"""Keysight (and Agilent / HP) drivers. Multimeters (34401A, 3446x, 3447x, EDU34450A) use the
common SCPI driver in dmm.py.

    KeysightScope   InfiniiVision X-Series: EDUX1052A/G, DSOX1000, DSOX/MSOX2000/3000/4000,
                    DSO-X / MSO-X (Agilent) (InfiniiVision programmer's guides)
    KeysightAFG     33500B / 33600A Trueform, EDU33210 series; 33210A / 33220A / 33250A
    KeysightPSU     E36300 / EDU36311A (per-channel outputs), E3631A, E364xA, E361xx, E362xx
"""

import math
import re

import numpy as np

from .afg import FunctionGenerator, is_highz
from .core import number, register
from .psu import PowerSupply
from .scope import Scope, acq_word, slope_word

KEYSIGHT = r"KEYSIGHT|AGILENT|HEWLETT|^HP"


# ════════════════════════════════════════════════════════════════
# Oscilloscopes
# ════════════════════════════════════════════════════════════════

@register
class KeysightScope(Scope):
    """InfiniiVision X-Series oscilloscope."""

    MAKER = KEYSIGHT
    MODELS = r"^(DSO|MSO|EDU)-?X"
    SRC = "CHANnel{}"
    RECORD_LENGTHS = (1_000, 10_000, 100_000, 1_000_000)        # points read_waveform asks for
    MEAS = dict(freq="FREQuency? {0}", period="PERiod? {0}", pk2pk="VPP? {0}", amplitude="VAMPlitude? {0}",
                mean="VAVerage? DISPlay,{0}", rms="VRMS? DISPlay,DC,{0}", crms="VRMS? CYCLe,DC,{0}",
                max="VMAX? {0}", min="VMIN? {0}", high="VTOP? {0}", low="VBASe? {0}", rise="RISetime? {0}",
                fall="FALLtime? {0}", pduty="DUTYcycle? {0}", nduty="NDUTy? {0}", pwidth="PWIDth? {0}",
                nwidth="NWIDth? {0}", povershoot="OVERshoot? {0}", phase="PHASe? {0},{1}", delay="DELay? {0},{1}")

    def __init__(self, handle, info=None):
        super().__init__(handle, info)
        self.points = 10_000

    # ── acquisition control ─────────────────────────────────────
    def run(self):
        self.write(":RUN")

    def stop(self):
        self.write(":STOP")

    def arm_single(self):
        self.write(":SINGle")

    def is_running(self):
        return bool(int(self._num(":OPERegister:CONDition?") or 0) & 8)       # bit 3: Run

    def force_trigger(self):
        self.write(":TRIGger:FORCe")

    def autoset(self):
        self.write(":AUToscale")
        self.wait()

    # ── vertical / horizontal ───────────────────────────────────
    def channel(self, ch, on=True, scale=None, position=None, offset=None, coupling=None, bandwidth=None,
                termination=None, probe=None, invert=None):
        C = f":CHANnel{ch}"
        with self.lock:
            self.write(f"{C}:DISPlay {1 if on else 0}")
            if not on:
                return
            if coupling is not None:
                self.write(f"{C}:COUPling {str(coupling).upper()[:2]}")
            if probe is not None:
                self.write(f"{C}:PROBe {float(probe):g}")
            if termination is not None:
                self.write(f"{C}:IMPedance {'FIFTy' if float(termination) < 1e3 else 'ONEMeg'}")
            if bandwidth is not None:
                self.write(f"{C}:BWLimit {0 if str(bandwidth).upper().startswith('FUL') else 1}")
            if scale is not None:
                self.write(f"{C}:SCALe {float(scale):.6g}")
            if offset is not None:
                self.write(f"{C}:OFFSet {float(offset):.6g}")
            elif position is not None:                      # no position control: move by offset instead
                s = float(scale) if scale is not None else self._num(f"{C}:SCALe?")
                self.write(f"{C}:OFFSet {-float(position) * s + 0.0:.6g}")
            if invert is not None:
                self.write(f"{C}:INVert {1 if invert else 0}")

    def hscale(self):
        return self._num(":TIMebase:SCALe?")

    def timebase(self, scale=None, position=None, record_length=None):
        with self.lock:
            if record_length is not None:
                self.points = int(record_length)
            if scale is not None:
                self.write(f":TIMebase:SCALe {float(scale):.6g}")
            if position is not None:
                self.write(":TIMebase:REFerence CENTer")
                self.write(f":TIMebase:POSition {self._delay_for(position, scale):.6g}")

    # ── trigger / acquisition mode ──────────────────────────────
    def trigger(self, source=None, level=None, slope=None, mode=None, coupling=None):
        with self.lock:
            self.write(":TRIGger:MODE EDGE")
            if source is not None:
                s = str(source).upper()
                self.write(f":TRIGger:EDGE:SOURce {'EXTernal' if s.startswith('EXT') else 'LINE' if s == 'LINE' else self.src(source)}")
            if coupling is not None:
                self.write(f":TRIGger:EDGE:COUPling {str(coupling).upper()}")
            if slope is not None:
                self.write(f":TRIGger:EDGE:SLOPe {dict(RISE='POSitive', FALL='NEGative', EITHER='EITHer')[slope_word(slope)]}")
            if level is not None:
                self.write(f":TRIGger:EDGE:LEVel {float(level):.6g}")
            if mode is not None:
                self.write(f":TRIGger:SWEep {'NORMal' if str(mode).upper().startswith('NORM') else 'AUTO'}")

    def trigger_source(self):
        return self.ch_number(self.query(":TRIGger:EDGE:SOURce?"))

    def acquisition(self, mode="sample", averages=16):
        m = acq_word(mode)
        with self.lock:
            self.write(f":ACQuire:TYPE {dict(SAMPLE='NORMal', AVERAGE='AVERage', HIRES='HRESolution', PEAK='PEAK')[m]}")
            if m == "AVERAGE":
                self.write(f":ACQuire:COUNt {int(averages)}")

    def _measure(self, token, src1, src2):
        return self._num(":MEASure:" + token.format(src1, src2))

    # ── waveform data ───────────────────────────────────────────
    def read_waveform(self, channel=1, points=None, fast=False):
        n = int(points or self.points)
        with self.lock:
            self.write(f":WAVeform:SOURce {self.src(channel)}")
            self.write(f":WAVeform:FORMat {'BYTE' if fast else 'WORD'}")
            self.write(":WAVeform:UNSigned 1")
            self.write(":WAVeform:BYTeorder MSBFirst")
            self.write(":WAVeform:POINts:MODE MAXimum")     # stopped: the full record, running: the display
            self.write(f":WAVeform:POINts {n}")
            pre = [float(x) for x in self.query(":WAVeform:PREamble?").split(",")]
            old = self.h.timeout
            self.h.timeout = max(old, 10000 + n // 50)
            try:
                raw = self.h.query_binary_values(":WAVeform:DATA?", datatype="B" if fast else "H",
                                                 is_big_endian=True, container=np.array)
            finally:
                self.h.timeout = old
        xinc, xorg, xref, yinc, yorg, yref = pre[4:10]
        raw = np.asarray(raw, dtype=float)
        i = np.arange(raw.size)
        return (i - xref) * xinc + xorg, (raw - yref) * yinc + yorg

    def screenshot(self, path="scope_screen.png"):
        return self._save_image(path, self.query_block(":DISPlay:DATA? PNG,COLor"))

    def state(self):
        st = {"channels": {}}
        for ch in range(1, self.channels + 1):
            C = f":CHANnel{ch}"
            scale = self._num(f"{C}:SCALe?") or 1.0
            st["channels"][ch] = dict(on=self.query(f"{C}:DISPlay?") in ("1", "ON"), scale=scale,
                                      coupling=self.query(f"{C}:COUPling?").upper(),
                                      position=-(self._num(f"{C}:OFFSet?") or 0.0) / scale)
        st["hscale"] = self.hscale()
        st["record"] = self.points
        st["trig_source"] = self.trigger_source()
        st["trig_slope"] = slope_word(self.query(":TRIGger:EDGE:SLOPe?"))
        st["trig_mode"] = "NORMAL" if self.query(":TRIGger:SWEep?").upper().startswith("NORM") else "AUTO"
        st["trig_level"] = self._num(":TRIGger:EDGE:LEVel?") or 0.0
        st["acq_mode"] = acq_word(self.query(":ACQuire:TYPE?"))
        st["running"] = self.is_running()
        return st


# ════════════════════════════════════════════════════════════════
# Function generators
# ════════════════════════════════════════════════════════════════

@register
class KeysightAFG(FunctionGenerator):
    """33500B / 33600A / EDU33210 Trueform generators, and the older 33210A / 33220A / 33250A.
    Channel 1 commands carry no channel number, so single-channel models accept them too."""

    MAKER = KEYSIGHT
    MODELS = r"^(335\d\d|336\d\d|EDU332\d\d|332[125]0A?$)"
    ARB_POINTS = (8, 65536)
    SHORT = {"SIN": "Sine", "SQU": "Square", "RAMP": "Ramp", "TRI": "Ramp", "PULS": "Pulse", "NOIS": "Noise",
             "DC": "DC", "ARB": "Arbitrary", "USER": "Arbitrary"}

    def __init__(self, handle, info=None):
        super().__init__(handle, info)
        self.legacy = self.model.startswith("332")            # 33210A / 33220A / 33250A

    def _S(self, ch):
        return "" if ch == 1 else f"SOURce{ch}:"

    def _O(self, ch):
        return "OUTPut" if ch == 1 else f"OUTPut{ch}"

    def _T(self, ch):
        return "TRIGger" if ch == 1 else f"TRIGger{ch}"

    def initialize(self, reset=False, outputs_off=True, load="highz"):
        super().initialize(reset, outputs_off, load)
        for ch in range(1, self.channels + 1):
            self.write(f"{self._S(ch)}VOLTage:UNIT VPP")
        self.check("initialize")
        return self

    def _function(self, ch, shape):
        name = dict(sine="SINusoid", square="SQUare", ramp="RAMP", pulse="PULSe", noise="NOISe", dc="DC",
                    arb="USER" if self.legacy else "ARB")[shape]
        self.write(f"{self._S(ch)}FUNCtion {name}")

    def _shape_params(self, ch, shape, symmetry=None, duty=None, width=None, rise=None, fall=None):
        S = self._S(ch)
        P = "PULSe" if self.legacy else "FUNCtion:PULSe"
        if shape == "ramp" and symmetry is not None:
            self.write(f"{S}FUNCtion:RAMP:SYMMetry {float(symmetry):.4g}")
        if shape == "square" and duty is not None:
            self.write(f"{S}FUNCtion:SQUare:DCYCle {float(duty):.4g}")
        if shape == "pulse":
            if width is not None:
                self.write(f"{S}{P}:WIDTh {float(width):.6g}")
            elif duty is not None:
                self.write(f"{S}{P}:DCYCle {float(duty):.6g}")
            if self.legacy and (rise is not None or fall is not None):
                self.write(f"{S}PULSe:TRANsition {float(rise if rise is not None else fall):.6g}")
            else:
                if rise is not None:
                    self.write(f"{S}{P}:TRANsition:LEADing {float(rise):.6g}")
                if fall is not None:
                    self.write(f"{S}{P}:TRANsition:TRAiling {float(fall):.6g}")

    def _arb(self, ch, samples, frequency):
        S = self._S(ch)
        values = ",".join(f"{v:.5f}" for v in samples)
        if self.legacy:
            self.write(f"DATA VOLATILE,{values}")
            self.write("FUNCtion:USER VOLATILE")
            self.write("FUNCtion USER")
            self.write(f"FREQuency {float(frequency):.12g}")
        else:
            self.write(f"{S}DATA:VOLatile:CLEar")
            self.write(f"{S}DATA:ARBitrary PYARB,{values}")
            self.write(f"{S}FUNCtion:ARBitrary PYARB")
            self.write(f"{S}FUNCtion ARB")
            self.write(f"{S}FUNCtion:ARBitrary:SRATe {float(frequency) * samples.size:.12g}")
        self.check("arbitrary upload")

    def _amplitude(self, ch):
        return self.query_float(f"{self._S(ch)}VOLTage?")

    def _plain(self, ch):
        self.write(f"{self._S(ch)}BURSt:STATe OFF")
        self.write(f"{self._S(ch)}SWEep:STATe OFF")

    def set_frequency(self, frequency, channel=1):
        self.write(f"{self._S(self._ch(channel))}FREQuency {float(frequency):.12g}")

    def set_amplitude(self, vpp, channel=1):
        self.write(f"{self._S(self._ch(channel))}VOLTage {float(vpp):.6g}")

    def set_offset(self, offset, channel=1):
        self.write(f"{self._S(self._ch(channel))}VOLTage:OFFSet {float(offset):.6g}")

    def set_phase(self, degrees, channel=1):
        self.write(f"{self._S(self._ch(channel))}PHASe {float(degrees):.6g}")

    def set_load(self, load, channel=1):
        self.write(f"{self._O(self._ch(channel))}:LOAD {'INFinity' if is_highz(load) else f'{float(load):.6g}'}")

    def set_polarity(self, inverted=False, channel=1):
        self.write(f"{self._O(self._ch(channel))}:POLarity {'INVerted' if inverted else 'NORMal'}")

    def output(self, on=True, channel=1):
        O = self._O(self._ch(channel))
        self.write(f"{O} {'ON' if on else 'OFF'}")
        return self.query(f"{O}?") in ("1", "ON")

    def burst(self, cycles, channel=1, interval=None, external=False, delay=None):
        ch = self._ch(channel)
        S, T = self._S(ch), self._T(ch)
        n = "INFinity" if (isinstance(cycles, str) or math.isinf(float(cycles))) else str(int(cycles))
        with self.lock:
            self.write(f"{S}SWEep:STATe OFF")
            self.write(f"{S}BURSt:MODE TRIGgered")
            self.write(f"{S}BURSt:NCYCles {n}")
            if interval is not None:
                self.write(f"{S}BURSt:INTernal:PERiod {float(interval):.6g}")
                self.write(f"{T}:SOURce IMMediate")
            else:
                self.write(f"{T}:SOURce {'EXTernal' if external else 'BUS'}")      # BUS: fires on trigger()
            if delay is not None:
                self.write(f"{T}:DELay {float(delay):.6g}")
            self.write(f"{S}BURSt:STATe ON")
            self.check("burst")

    def sweep(self, start, stop, time, channel=1, spacing="linear", manual=False):
        ch = self._ch(channel)
        S = self._S(ch)
        with self.lock:
            self.write(f"{S}BURSt:STATe OFF")
            self.write(f"{S}FREQuency:STARt {float(start):.12g}")
            self.write(f"{S}FREQuency:STOP {float(stop):.12g}")
            self.write(f"{S}SWEep:TIME {float(time):.6g}")
            self.write(f"{S}SWEep:SPACing {'LOGarithmic' if str(spacing).lower().startswith('log') else 'LINear'}")
            self.write(f"{self._T(ch)}:SOURce {'BUS' if manual else 'IMMediate'}")
            self.write(f"{S}SWEep:STATe ON")
            self.check("sweep")

    def state(self, channel=1):
        ch = self._ch(channel)
        S, O = self._S(ch), self._O(ch)
        func = self.query(f"{S}FUNCtion?").upper().strip('"')
        load = number(self.query(f"{O}:LOAD?"))
        st = dict(shape=self.SHORT.get(func, func), freq=self.query_float(f"{S}FREQuency?"),
                  vpp=self._amplitude(ch), offset=self.query_float(f"{S}VOLTage:OFFSet?"),
                  output=self.query(f"{O}?") in ("1", "ON"), load=math.inf if load is None else load)
        P = "PULSe" if self.legacy else "FUNCtion:PULSe"
        for key, cmd in (("symmetry", f"{S}FUNCtion:RAMP:SYMMetry?"), ("duty", f"{S}{P}:DCYCle?")):
            try:
                st[key] = self.query_float(cmd)
            except Exception:
                st[key] = 50.0
        self.errors()
        return st


# ════════════════════════════════════════════════════════════════
# Power supplies
# ════════════════════════════════════════════════════════════════

@register
class KeysightPSU(PowerSupply):
    """E36300 series and EDU36311A switch each output on its own (channel lists); the E3631A and
    E364xA have one output switch for all outputs."""

    MAKER = KEYSIGHT
    MODELS = r"^(E36\d\d|EDU36\d\d)"
    CHANNEL_RULES = ((r"^(E3630|E3631|EDU3631)", 3), (r"^E3644", 4), (r"^(E364[6-9]|E36233)", 2))

    def __init__(self, handle, info=None):
        super().__init__(handle, info)
        self.per_channel = bool(re.match(r"^(E3631\d|EDU363|E3644|E3623)", self.model))

    def output(self, on=True, channel=1):
        ch = self._ch(channel)
        if self.per_channel:
            self.write(f"OUTPut {'ON' if on else 'OFF'},(@{ch})")
            return self.is_on(ch)
        self.write(f"OUTPut {'ON' if on else 'OFF'}")          # this model switches all outputs together
        return self.is_on(ch)

    def is_on(self, channel=1):
        q = f"OUTPut? (@{self._ch(channel)})" if self.per_channel else "OUTPut?"
        return self.query(q).upper() in ("1", "ON")
