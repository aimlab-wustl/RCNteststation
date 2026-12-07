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
# instruments/rigol.py  —  Rigol oscilloscopes, generators, supplies
# ============================================================
"""Rigol drivers.

    RigolScope   DS1000Z / MSO1000Z, DS2000, MSO5000, DS/MSO7000, MSO8000, DHO800 / 900 / 1000 / 4000
                 (DS1000Z and MSO7000 programming guides)
    RigolAFG     DG800, DG900, DG1000Z, DG2000, DG4000, DG5000 (DG1000Z programming guide)
    RigolPSU     DP700, DP800 (DP831 / DP832 / DP821 / DP811), DP900, DP2000 (DP800 programming guide)
"""

import math

import numpy as np

from .afg import FunctionGenerator, is_highz
from .core import number, register
from .psu import PowerSupply
from .scope import Scope, acq_word, slope_word


# ════════════════════════════════════════════════════════════════
# Oscilloscopes
# ════════════════════════════════════════════════════════════════

@register
class RigolScope(Scope):
    """Rigol DS / MSO / DHO oscilloscope. record_length (timebase) is how many points
    read_waveform reads at most: the whole memory when the scope is stopped, the screen
    (1200 points on the DS1000Z) while it runs."""

    MAKER = r"RIGOL"
    MODELS = r"^(DS1\d{3}Z|MSO1\d{3}Z|DS[2-8]\d{3}|MSO[2-8]\d{3}|DS70|DHO)"
    SRC = "CHANnel{}"
    RECORD_LENGTHS = (1_200, 12_000, 120_000, 1_200_000)
    CHUNK = 250_000                             # most points per :WAVeform:DATA? in BYTE format
    MEAS = dict(freq="FREQuency", period="PERiod", pk2pk="VPP", amplitude="VAMP", mean="VAVG", rms="VRMS",
                crms="PVRMS", max="VMAX", min="VMIN", high="VTOP", low="VBASe", rise="RTIMe", fall="FTIMe",
                pduty="PDUTy", nduty="NDUTy", pwidth="PWIDth", nwidth="NWIDth", povershoot="OVERshoot",
                phase="RPHase", delay="RDELay")

    def __init__(self, handle, info=None):
        super().__init__(handle, info)
        self.points = 12_000

    # ── acquisition control ─────────────────────────────────────
    def run(self):
        self.write(":RUN")

    def stop(self):
        self.write(":STOP")

    def arm_single(self):
        self.write(":SINGle")

    def is_running(self):
        return self.query(":TRIGger:STATus?").upper() != "STOP"         # TD, WAIT, RUN, AUTO or STOP

    def force_trigger(self):
        self.write(":TFORce")

    def autoset(self):
        self.write(":AUToset" if self.model.startswith("DHO") else ":AUToscale")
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
                self.write(f"{C}:COUPling {str(coupling).upper()}")
            if probe is not None:
                self.write(f"{C}:PROBe {float(probe):g}")
            if termination is not None:
                self.write(f"{C}:IMPedance {'FIFTy' if float(termination) < 1e3 else 'OMEG'}")
            if bandwidth is not None:
                self.write(f"{C}:BWLimit {'OFF' if str(bandwidth).upper().startswith('FUL') else '20M'}")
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
        return self._num(":TIMebase:MAIN:SCALe?")

    def timebase(self, scale=None, position=None, record_length=None):
        with self.lock:
            if record_length is not None:
                self.points = int(record_length)
            if scale is not None:
                self.write(f":TIMebase:MAIN:SCALe {float(scale):.6g}")
            if position is not None:
                self.write(f":TIMebase:MAIN:OFFSet {self._delay_for(position, scale):.6g}")

    # ── trigger / acquisition mode ──────────────────────────────
    def trigger(self, source=None, level=None, slope=None, mode=None, coupling=None):
        with self.lock:
            self.write(":TRIGger:MODE EDGE")
            if source is not None:
                s = str(source).upper()
                self.write(f":TRIGger:EDGe:SOURce {'EXT' if s.startswith('EXT') else 'AC' if s == 'LINE' else self.src(source)}")
            if coupling is not None:
                self.write(f":TRIGger:COUPling {str(coupling).upper()}")
            if slope is not None:
                self.write(f":TRIGger:EDGe:SLOPe {dict(RISE='POSitive', FALL='NEGative', EITHER='RFALl')[slope_word(slope)]}")
            if level is not None:
                self.write(f":TRIGger:EDGe:LEVel {float(level):.6g}")
            if mode is not None:
                self.write(f":TRIGger:SWEep {'NORMal' if str(mode).upper().startswith('NORM') else 'AUTO'}")

    def trigger_source(self):
        return self.ch_number(self.query(":TRIGger:EDGe:SOURce?"))

    def acquisition(self, mode="sample", averages=16):
        m = acq_word(mode)
        with self.lock:
            self.write(f":ACQuire:TYPE {dict(SAMPLE='NORMal', AVERAGE='AVERages', HIRES='HRESolution', PEAK='PEAK')[m]}")
            if m == "AVERAGE":
                self.write(f":ACQuire:AVERages {2 ** max(1, round(math.log2(max(2, int(averages)))))}")

    def _measure(self, token, src1, src2):
        return self._num(f":MEASure:ITEM? {token},{src1}" + (f",{src2}" if src2 else ""))

    # ── waveform data ───────────────────────────────────────────
    def read_waveform(self, channel=1, points=None, fast=False):
        """8-bit data (Rigol: volts = (byte - YORigin - YREFerence) * YINCrement)."""
        n = int(points or self.points)
        with self.lock:
            stopped = not self.is_running()
            self.write(f":WAVeform:SOURce {self.src(channel)}")
            self.write(f":WAVeform:MODE {'RAW' if stopped else 'NORMal'}")
            self.write(":WAVeform:FORMat BYTE")
            pre = [float(x) for x in self.query(":WAVeform:PREamble?").split(",")]
            total = min(int(pre[2]), n)
            parts, start = [], 1
            old = self.h.timeout
            self.h.timeout = max(old, 20000)
            try:
                while start <= total:
                    stop = min(start + self.CHUNK - 1, total)
                    self.write(f":WAVeform:STARt {start}")
                    self.write(f":WAVeform:STOP {stop}")
                    parts.append(np.asarray(self.h.query_binary_values(":WAVeform:DATA?", datatype="B",
                                                                       container=np.array), dtype=float))
                    start = stop + 1
            finally:
                self.h.timeout = old
        xinc, xorg, xref, yinc, yorg, yref = pre[4:10]
        raw = np.concatenate(parts) if parts else np.zeros(0)
        i = np.arange(raw.size)
        return (i - xref) * xinc + xorg, (raw - yorg - yref) * yinc

    def screenshot(self, path="scope_screen.png"):
        cmd = ":DISPlay:DATA? ON,OFF,PNG" if self.model.endswith("Z") or "Z-" in self.model else ":DISPlay:DATA? PNG"
        return self._save_image(path, self.query_block(cmd))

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
        st["trig_slope"] = slope_word(self.query(":TRIGger:EDGe:SLOPe?"))
        st["trig_mode"] = "NORMAL" if self.query(":TRIGger:SWEep?").upper().startswith("NORM") else "AUTO"
        st["trig_level"] = self._num(":TRIGger:EDGe:LEVel?") or 0.0
        st["acq_mode"] = acq_word(self.query(":ACQuire:TYPE?"))
        st["running"] = self.is_running()
        return st


# ════════════════════════════════════════════════════════════════
# Function generators
# ════════════════════════════════════════════════════════════════

@register
class RigolAFG(FunctionGenerator):
    """Rigol DG function / arbitrary waveform generator."""

    MAKER = r"RIGOL"
    MODELS = r"^DG\d"
    ARB_POINTS = (8, 16384)
    FUNC = dict(sine="SINusoid", square="SQUare", ramp="RAMP", pulse="PULSe", noise="NOISe", dc="DC")
    SHORT = {"SIN": "Sine", "SQU": "Square", "RAMP": "Ramp", "PULS": "Pulse", "NOIS": "Noise", "DC": "DC",
             "USER": "Arbitrary", "ARB": "Arbitrary"}

    def initialize(self, reset=False, outputs_off=True, load="highz"):
        super().initialize(reset, outputs_off, load)
        for ch in range(1, self.channels + 1):
            self.write(f":SOURce{ch}:VOLTage:UNIT VPP")
        self.check("initialize")
        return self

    def _function(self, ch, shape):
        self.write(f":SOURce{ch}:FUNCtion {self.FUNC[shape]}")

    def _shape_params(self, ch, shape, symmetry=None, duty=None, width=None, rise=None, fall=None):
        F = f":SOURce{ch}:FUNCtion"
        if shape == "ramp" and symmetry is not None:
            self.write(f"{F}:RAMP:SYMMetry {float(symmetry):.4g}")
        if shape == "square" and duty is not None:
            self.write(f"{F}:SQUare:DCYCle {float(duty):.4g}")
        if shape == "pulse":
            if width is not None:
                self.write(f"{F}:PULSe:WIDTh {float(width):.6g}")
            elif duty is not None:
                self.write(f"{F}:PULSe:DCYCle {float(duty):.6g}")
            if rise is not None:
                self.write(f"{F}:PULSe:TRANsition:LEADing {float(rise):.6g}")
            if fall is not None:
                self.write(f"{F}:PULSe:TRANsition:TRAiling {float(fall):.6g}")

    def _arb(self, ch, samples, frequency):
        """Float values -1..+1 into volatile memory; this also selects the arbitrary waveform."""
        self.write(f":SOURce{ch}:TRACe:DATA VOLATILE," + ",".join(f"{v:.5f}" for v in samples))
        self.write(f":SOURce{ch}:FREQuency {float(frequency):.12g}")
        self.check("arbitrary upload")

    def _amplitude(self, ch):
        return self.query_float(f":SOURce{ch}:VOLTage?")

    def _plain(self, ch):
        self.write(f":SOURce{ch}:BURSt OFF")
        self.write(f":SOURce{ch}:SWEep:STATe OFF")

    def set_frequency(self, frequency, channel=1):
        self.write(f":SOURce{self._ch(channel)}:FREQuency {float(frequency):.12g}")

    def set_amplitude(self, vpp, channel=1):
        self.write(f":SOURce{self._ch(channel)}:VOLTage {float(vpp):.6g}")

    def set_offset(self, offset, channel=1):
        self.write(f":SOURce{self._ch(channel)}:VOLTage:OFFSet {float(offset):.6g}")

    def set_phase(self, degrees, channel=1):
        self.write(f":SOURce{self._ch(channel)}:PHASe {float(degrees) % 360:.6g}")

    def set_load(self, load, channel=1):
        self.write(f":OUTPut{self._ch(channel)}:LOAD {'INFinity' if is_highz(load) else f'{float(load):.6g}'}")

    def set_polarity(self, inverted=False, channel=1):
        self.write(f":OUTPut{self._ch(channel)}:POLarity {'INVerted' if inverted else 'NORMal'}")

    def output(self, on=True, channel=1):
        ch = self._ch(channel)
        self.write(f":OUTPut{ch} {'ON' if on else 'OFF'}")
        return self.query(f":OUTPut{ch}?").upper() in ("1", "ON")

    def burst(self, cycles, channel=1, interval=None, external=False, delay=None):
        ch = self._ch(channel)
        B = f":SOURce{ch}:BURSt"
        endless = isinstance(cycles, str) or math.isinf(float(cycles))
        with self.lock:
            self.write(f":SOURce{ch}:SWEep:STATe OFF")
            self.write(f"{B}:MODE {'INFinity' if endless else 'TRIGgered'}")
            if not endless:
                self.write(f"{B}:NCYCles {int(cycles)}")
            if interval is not None:
                self.write(f"{B}:INTernal:PERiod {float(interval):.6g}")
            self.write(f"{B}:TRIGger:SOURce {'INTernal' if interval is not None else 'EXTernal' if external else 'MANual'}")
            if delay is not None:
                self.write(f"{B}:TDELay {float(delay):.6g}")
            self.write(f"{B} ON")
            self.check("burst")

    def sweep(self, start, stop, time, channel=1, spacing="linear", manual=False):
        ch = self._ch(channel)
        S = f":SOURce{ch}"
        with self.lock:
            self.write(f"{S}:BURSt OFF")
            self.write(f"{S}:FREQuency:STARt {float(start):.12g}")
            self.write(f"{S}:FREQuency:STOP {float(stop):.12g}")
            self.write(f"{S}:SWEep:TIME {float(time):.6g}")
            self.write(f"{S}:SWEep:SPACing {'LOGarithmic' if str(spacing).lower().startswith('log') else 'LINear'}")
            self.write(f"{S}:SWEep:TRIGger:SOURce {'MANual' if manual else 'INTernal'}")
            self.write(f"{S}:SWEep:STATe ON")
            self.check("sweep")

    def state(self, channel=1):
        ch = self._ch(channel)
        S = f":SOURce{ch}"
        func = self.query(f"{S}:FUNCtion?").upper()
        load = number(self.query(f":OUTPut{ch}:LOAD?"))
        st = dict(shape=self.SHORT.get(func[:4], func), freq=self.query_float(f"{S}:FREQuency?"),
                  vpp=self._amplitude(ch), offset=self.query_float(f"{S}:VOLTage:OFFSet?"),
                  output=self.query(f":OUTPut{ch}?").upper() in ("1", "ON"),
                  load=math.inf if load is None else load)
        for key, cmd in (("symmetry", f"{S}:FUNCtion:RAMP:SYMMetry?"), ("duty", f"{S}:FUNCtion:PULSe:DCYCle?")):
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
class RigolPSU(PowerSupply):
    """Rigol DP power supply (outputs switched with :OUTPut CHn,ON)."""

    MAKER = r"RIGOL"
    MODELS = r"^DP\d"
    CHANNEL_RULES = ((r"^(DP83|DP93|DP2031|DP1308)", 3), (r"^DP82", 2))

    def output(self, on=True, channel=1):
        ch = self._ch(channel)
        self.write(f":OUTPut:STATe CH{ch},{'ON' if on else 'OFF'}")
        return self.is_on(ch)

    def is_on(self, channel=1):
        return self.query(f":OUTPut:STATe? CH{self._ch(channel)}").upper() in ("1", "ON")
