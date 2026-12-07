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
# instruments/siglent.py  —  Siglent oscilloscopes, generators, supplies
# ============================================================
"""Siglent drivers. Siglent has two oscilloscope command sets.

    SiglentScope     SDS800X HD, SDS1000X HD, SDS2000X Plus / HD, SDS3000X HD, SDS5000X, SDS6000
                     (SDS Series Programming Guide EN11, SCPI tree commands)
    SiglentScopeOld  SDS1000X-E, SDS1000X / X+, SDS2000X(-E) (Programming Guide PG01-E02D: C1:VDIV, PAVA?, WF?)
    SiglentAFG       SDG800 / SDG1000 / SDG1000X / SDG2000X / SDG6000X (C1:BSWV ... commands)
    SiglentPSU       SPD3303X / X-E / C, SPD1305X, SPD1168X (CH1:VOLTage ...; paced, as Siglent recommends)

Siglent generators and supplies have no reliable error queue over SCPI, so their errors() is empty.
"""

import math
import struct
import time

import numpy as np

from .afg import FunctionGenerator, is_highz
from .core import InstrumentError, number, register
from .psu import PowerSupply
from .scope import Scope, acq_word, slope_word


def _last(text):
    """'C1:PAVA FREQ,1.000E+03Hz' -> 1000.0 (value after the last comma); '****' -> None."""
    return number(str(text).rsplit(",", 1)[-1])


# ════════════════════════════════════════════════════════════════
# Oscilloscopes, current command set
# ════════════════════════════════════════════════════════════════

@register
class SiglentScope(Scope):
    """Siglent SDS oscilloscope with the SCPI tree command set. record_length (timebase) is how
    many points read_waveform reads at most."""

    MAKER = r"SIGLENT"
    MODELS = r"^SDS(\d{3,4}X(HD|PLUS)|[567]\d{3})"
    SRC = "C{}"
    RECORD_LENGTHS = (10_000, 100_000, 1_000_000, 10_000_000)
    MEAS = dict(freq="FREQ", period="PER", pk2pk="PKPK", amplitude="AMPL", mean="MEAN", rms="RMS", crms="CRMS",
                max="MAX", min="MIN", high="TOP", low="BASE", rise="RISE", fall="FALL", pduty="DUTY",
                nduty="NDUTY", pwidth="PWID", nwidth="NWID", povershoot="OVSP", novershoot="OVSN",
                phase="PHA", delay="SKEW")

    def __init__(self, handle, info=None):
        super().__init__(handle, info)
        self.points = 100_000
        self.word = "HD" in self.model                     # 12-bit models: 16-bit transfer

    def run(self):
        self.write(":TRIGger:RUN")

    def stop(self):
        self.write(":TRIGger:STOP")

    def arm_single(self):
        self.write(":TRIGger:MODE SINGle")

    def is_running(self):
        return not self.query(":TRIGger:STATus?").upper().startswith("STOP")

    def force_trigger(self):
        self.write(":TRIGger:MODE FTRIG")

    def autoset(self):
        self.write(":AUToset")
        self.wait()

    def channel(self, ch, on=True, scale=None, position=None, offset=None, coupling=None, bandwidth=None,
                termination=None, probe=None, invert=None):
        C = f":CHANnel{ch}"
        with self.lock:
            self.write(f"{C}:SWITch {'ON' if on else 'OFF'}")
            if not on:
                return
            if coupling is not None:
                self.write(f"{C}:COUPling {str(coupling).upper()}")
            if probe is not None:
                self.write(f"{C}:PROBe VALue,{float(probe):g}")
            if termination is not None:
                self.write(f"{C}:IMPedance {'FIFTy' if float(termination) < 1e3 else 'ONEMeg'}")
            if bandwidth is not None:
                self.write(f"{C}:BWLimit {'FULL' if str(bandwidth).upper().startswith('FUL') else '20M'}")
            if scale is not None:
                self.write(f"{C}:SCALe {float(scale):.6g}")
            if offset is not None:
                self.write(f"{C}:OFFSet {float(offset):.6g}")
            elif position is not None:
                s = float(scale) if scale is not None else self._num(f"{C}:SCALe?")
                self.write(f"{C}:OFFSet {-float(position) * s + 0.0:.6g}")
            if invert is not None:
                self.write(f"{C}:INVert {'ON' if invert else 'OFF'}")

    def hscale(self):
        return self._num(":TIMebase:SCALe?")

    def timebase(self, scale=None, position=None, record_length=None):
        with self.lock:
            if record_length is not None:
                self.points = int(record_length)
            if scale is not None:
                self.write(f":TIMebase:SCALe {float(scale):.6g}")
            if position is not None:
                self.write(f":TIMebase:DELay {self._delay_for(position, scale):.6g}")

    def trigger(self, source=None, level=None, slope=None, mode=None, coupling=None):
        with self.lock:
            self.write(":TRIGger:TYPE EDGE")
            if source is not None:
                s = str(source).upper()
                self.write(f":TRIGger:EDGE:SOURce {'EX' if s.startswith('EXT') else s if s == 'LINE' else self.src(source)}")
            if coupling is not None:
                self.write(f":TRIGger:EDGE:COUPling {str(coupling).upper()}")
            if slope is not None:
                self.write(f":TRIGger:EDGE:SLOPe {dict(RISE='RISing', FALL='FALLing', EITHER='ALTernate')[slope_word(slope)]}")
            if level is not None:
                self.write(f":TRIGger:EDGE:LEVel {float(level):.6g}")
            if mode is not None:
                self.write(f":TRIGger:MODE {'NORMal' if str(mode).upper().startswith('NORM') else 'AUTO'}")

    def trigger_source(self):
        return self.ch_number(self.query(":TRIGger:EDGE:SOURce?"))

    def acquisition(self, mode="sample", averages=16):
        m = acq_word(mode)
        arg = dict(SAMPLE="NORMal", PEAK="PEAK", HIRES="ERES", AVERAGE=f"AVERage,{int(averages)}")[m]
        self.write(f":ACQuire:TYPE {arg}")

    def _measure(self, token, src1, src2):
        self.write(":MEASure ON")
        if src2:                                            # two-source items are 'advanced' measurements
            self.write(":MEASure:MODE ADVanced")
            self.write(":MEASure:ADVanced:P1 ON")
            self.write(f":MEASure:ADVanced:P1:TYPE {token}")
            self.write(f":MEASure:ADVanced:P1:SOURce1 {src1}")
            self.write(f":MEASure:ADVanced:P1:SOURce2 {src2}")
            return self._num(":MEASure:ADVanced:P1:VALue?")
        self.write(":MEASure:MODE SIMPle")
        self.write(f":MEASure:SIMPle:SOURce {src1}")
        self.write(f":MEASure:SIMPle:ITEM {token},ON")
        return self._num(f":MEASure:SIMPle:VALue? {token}")

    def read_waveform(self, channel=1, points=None, fast=False):
        """volts = code * (V/div) / (codes per div) - offset, from the binary preamble."""
        n = int(points or self.points)
        word = self.word
        with self.lock:
            self.write(f":WAVeform:SOURce {self.src(channel)}")
            self.write(":WAVeform:STARt 0")
            self.write(f":WAVeform:POINt {n}")
            self.write(f":WAVeform:WIDTh {'WORD' if word else 'BYTE'}")
            self.write(":WAVeform:BYTeorder LSB")
            pre = self.query_block(":WAVeform:PREamble?")
            tdiv = self.hscale()
            old = self.h.timeout
            self.h.timeout = max(old, 10000 + n // 50)
            try:
                raw = self.h.query_binary_values(":WAVeform:DATA?", datatype="h" if word else "b",
                                                 is_big_endian=False, container=np.array)
            finally:
                self.h.timeout = old
        vdiv, voff, code_per_div = struct.unpack_from("<fff", pre, 156)
        interval = struct.unpack_from("<f", pre, 176)[0]
        delay = struct.unpack_from("<d", pre, 180)[0]
        raw = np.asarray(raw, dtype=float)
        t = -delay - 5 * tdiv + interval * np.arange(raw.size)
        return t, raw * vdiv / code_per_div - voff

    def screenshot(self, path="scope_screen.png"):
        return self._save_image(path, self.query_block(":PRINt? PNG"))

    def state(self):
        st = {"channels": {}}
        for ch in range(1, self.channels + 1):
            C = f":CHANnel{ch}"
            scale = self._num(f"{C}:SCALe?") or 1.0
            st["channels"][ch] = dict(on=self.query(f"{C}:SWITch?").upper() in ("1", "ON"), scale=scale,
                                      coupling=self.query(f"{C}:COUPling?").upper(),
                                      position=-(self._num(f"{C}:OFFSet?") or 0.0) / scale)
        st["hscale"] = self.hscale()
        st["record"] = self.points
        st["trig_source"] = self.trigger_source()
        st["trig_slope"] = slope_word(self.query(":TRIGger:EDGE:SLOPe?"))
        st["trig_mode"] = "NORMAL" if self.query(":TRIGger:MODE?").upper().startswith("NORM") else "AUTO"
        st["trig_level"] = self._num(":TRIGger:EDGE:LEVel?") or 0.0
        st["acq_mode"] = acq_word(self.query(":ACQuire:TYPE?"))
        st["running"] = self.is_running()
        return st


# ════════════════════════════════════════════════════════════════
# Oscilloscopes, older command set
# ════════════════════════════════════════════════════════════════

@register
class SiglentScopeOld(Scope):
    """Siglent SDS1000X-E, SDS1000X / X+ and SDS2000X(-E). record_length is how many points
    read_waveform reads at most."""

    MAKER = r"SIGLENT"
    MODELS = r"^SDS[12]\d{3}X(-E|E|\+)?$"
    SRC = "C{}"
    RECORD_LENGTHS = (14_000, 140_000, 1_400_000, 14_000_000)
    MEAS = dict(freq="FREQ", period="PER", pk2pk="PKPK", amplitude="AMPL", mean="MEAN", rms="RMS", crms="CRMS",
                max="MAX", min="MIN", high="TOP", low="BASE", rise="RISE", fall="FALL", pduty="DUTY",
                nduty="NDUTY", pwidth="PWID", nwidth="NWID", povershoot="OVSP", novershoot="OVSN",
                phase="PHA", delay="FRR")

    def __init__(self, handle, info=None):
        super().__init__(handle, info)
        self.points = 140_000
        self.grid = 14 if self.model.startswith("SDS1") else 10        # horizontal divisions

    def initialize(self, reset=False):
        super().initialize(reset)
        self.write("CHDR OFF")                              # replies without the command header
        return self

    def errors(self):
        return []

    def run(self):
        if self.query("TRMD?").upper().startswith(("STOP", "SING")):
            self.write("TRMD AUTO")
        self.write("ARM")

    def stop(self):
        self.write("STOP")

    def arm_single(self):
        self.write("TRMD SINGLE")
        self.write("ARM")

    def is_running(self):
        return not self.query("SAST?").upper().startswith("STOP")

    def force_trigger(self):
        self.write("FRTR")

    def autoset(self):
        self.write("ASET")
        self.wait()

    def trigger_level_50(self):
        self.write("SET50")

    def channel(self, ch, on=True, scale=None, position=None, offset=None, coupling=None, bandwidth=None,
                termination=None, probe=None, invert=None):
        C = f"C{ch}"
        with self.lock:
            self.write(f"{C}:TRA {'ON' if on else 'OFF'}")
            if not on:
                return
            if coupling is not None or termination is not None:
                old = self.query(f"{C}:CPL?").upper()               # D1M, A1M, D50, A50 or GND
                cp = str(coupling).upper() if coupling is not None else ("AC" if old.startswith("A") else "DC")
                imp = ("50" if float(termination) < 1e3 else "1M") if termination is not None else \
                    ("50" if old.endswith("50") else "1M")
                self.write(f"{C}:CPL {'GND' if cp == 'GND' else ('A' if cp == 'AC' else 'D') + imp}")
            if probe is not None:
                self.write(f"{C}:ATTN {float(probe):g}")
            if bandwidth is not None:
                self.write(f"BWL {C},{'OFF' if str(bandwidth).upper().startswith('FUL') else 'ON'}")
            if scale is not None:
                self.write(f"{C}:VDIV {float(scale):.6g}")
            if offset is not None:
                self.write(f"{C}:OFST {float(offset):.6g}")
            elif position is not None:
                s = float(scale) if scale is not None else self._num(f"{C}:VDIV?")
                self.write(f"{C}:OFST {-float(position) * s + 0.0:.6g}")
            if invert is not None:
                self.write(f"{C}:INVS {'ON' if invert else 'OFF'}")

    def hscale(self):
        return self._num("TDIV?")

    def timebase(self, scale=None, position=None, record_length=None):
        with self.lock:
            if record_length is not None:
                self.points = int(record_length)
            if scale is not None:
                self.write(f"TDIV {float(scale):.6g}")
            if position is not None:
                self.write(f"TRDL {self._delay_for(position, scale) * self.grid / 10:.6g}")

    def trigger_source(self):
        parts = [p.strip().upper() for p in self.query("TRSE?").split(",")]
        src = parts[parts.index("SR") + 1] if "SR" in parts else "C1"
        return self.ch_number(src)

    def trigger(self, source=None, level=None, slope=None, mode=None, coupling=None):
        with self.lock:
            src = self.src(source) if source is not None else self.src(self.trigger_source())
            if source is not None:
                s = str(source).upper()
                src = "EX" if s.startswith("EXT") else s if s == "LINE" else src
                self.write(f"TRSE EDGE,SR,{src},HT,OFF")
            if coupling is not None:
                self.write(f"{src}:TRCP {str(coupling).upper()}")
            if slope is not None:
                self.write(f"{src}:TRSL {dict(RISE='POS', FALL='NEG', EITHER='WINDOW')[slope_word(slope)]}")
            if level is not None:
                self.write(f"{src}:TRLV {float(level):.6g}")
            if mode is not None:
                self.write(f"TRMD {'NORM' if str(mode).upper().startswith('NORM') else 'AUTO'}")

    def acquisition(self, mode="sample", averages=16):
        m = acq_word(mode)
        self.write("ACQW " + dict(SAMPLE="SAMPLING", PEAK="PEAK_DETECT", HIRES="HIGH_RES",
                                  AVERAGE=f"AVERAGE,{int(averages)}")[m])

    def _measure(self, token, src1, src2):
        if src2:
            self.write(f"MEAD {token},{src1}-{src2}")          # turn the delay / phase measurement on
            return _last(self.query(f"{src1}-{src2}:MEAD? {token}"))
        return _last(self.query(f"{src1}:PAVA? {token}"))

    def _read_reply(self, cmd, until_block=True):
        """Raw reply bytes (binary block or a BMP), read with the termination character off."""
        with self.lock:
            old_t, old_term = self.h.timeout, self.h.read_termination
            self.h.timeout, self.h.read_termination = 30000, None
            try:
                self.h.write(cmd)
                data = self.h.read_raw()
                for _ in range(10000):
                    i = data.find(b"#")
                    if until_block and i >= 0 and len(data) > i + 2:
                        nd = int(data[i + 1:i + 2])
                        if len(data) >= i + 2 + nd and len(data) >= i + 2 + nd + int(data[i + 2:i + 2 + nd]):
                            return data[i + 2 + nd:i + 2 + nd + int(data[i + 2:i + 2 + nd])]
                    if not until_block and data[:2] == b"BM" and len(data) >= int.from_bytes(data[2:6], "little"):
                        return data
                    data += self.h.read_raw()
            finally:
                self.h.timeout, self.h.read_termination = old_t, old_term
        raise InstrumentError("incomplete reply from the scope")

    def read_waveform(self, channel=1, points=None, fast=False):
        """8-bit data: volts = code * (V/div) / 25 - offset; t from the time base and sample rate."""
        src = self.src(channel)
        n = int(points or self.points)
        vdiv, ofst = self._num(f"{src}:VDIV?"), self._num(f"{src}:OFST?")
        tdiv, sara = self.hscale(), self._num("SARA?")
        self.write(f"WFSU SP,0,NP,{n},FP,0")
        raw = np.frombuffer(self._read_reply(f"{src}:WF? DAT2"), dtype=np.int8).astype(float)
        t = -tdiv * self.grid / 2 + np.arange(raw.size) / sara
        return t, raw * vdiv / 25.0 - ofst

    def screenshot(self, path="scope_screen.png"):
        return self._save_image(path, self._read_reply("SCDP", until_block=False))

    def state(self):
        st = {"channels": {}}
        for ch in range(1, self.channels + 1):
            C = f"C{ch}"
            scale = self._num(f"{C}:VDIV?") or 1.0
            cpl = self.query(f"{C}:CPL?").upper()
            st["channels"][ch] = dict(on=self.query(f"{C}:TRA?").upper() in ("1", "ON"), scale=scale,
                                      coupling="GND" if cpl.startswith("G") else "AC" if cpl.startswith("A") else "DC",
                                      position=-(self._num(f"{C}:OFST?") or 0.0) / scale)
        st["hscale"] = self.hscale()
        st["record"] = self.points
        src = self.trigger_source()
        st["trig_source"] = src
        st["trig_slope"] = slope_word(self.query(f"{self.src(src)}:TRSL?"))
        st["trig_mode"] = "NORMAL" if self.query("TRMD?").upper().startswith("NORM") else "AUTO"
        st["trig_level"] = self._num(f"{self.src(src)}:TRLV?") or 0.0
        st["acq_mode"] = acq_word(self.query("ACQW?"))
        st["running"] = self.is_running()
        return st


# ════════════════════════════════════════════════════════════════
# Function generators
# ════════════════════════════════════════════════════════════════

@register
class SiglentAFG(FunctionGenerator):
    """Siglent SDG generator. Settings use C<n>:BSWV key,value pairs."""

    MAKER = r"SIGLENT"
    MODELS = r"^SDG\d"
    ARB_POINTS = (8, 16384)
    WVTP = dict(sine="SINE", square="SQUARE", ramp="RAMP", pulse="PULSE", noise="NOISE", dc="DC", arb="ARB")
    SHORT = {"SINE": "Sine", "SQUARE": "Square", "RAMP": "Ramp", "PULSE": "Pulse", "NOISE": "Noise", "DC": "DC",
             "ARB": "Arbitrary"}

    def errors(self):
        return []

    def _bswv(self, ch, **pairs):
        self.write(f"C{ch}:BSWV " + ",".join(f"{k},{v}" for k, v in pairs.items()))

    def _pairs(self, cmd):
        """'C1:BSWV WVTP,SINE,FRQ,1000HZ,...' -> {'WVTP': 'SINE', 'FRQ': '1000HZ', ...}."""
        body = self.query(cmd).split(" ", 1)[-1]
        items = [x.strip() for x in body.split(",")]
        return {items[i].upper(): items[i + 1] for i in range(0, len(items) - 1, 2)}

    def _function(self, ch, shape):
        self._bswv(ch, WVTP=self.WVTP[shape])

    def _shape_params(self, ch, shape, symmetry=None, duty=None, width=None, rise=None, fall=None):
        if shape == "ramp" and symmetry is not None:
            self._bswv(ch, SYM=f"{float(symmetry):.4g}")
        if shape in ("square", "pulse") and duty is not None and width is None:
            self._bswv(ch, DUTY=f"{float(duty):.4g}")
        if shape == "pulse":
            if width is not None:
                self._bswv(ch, WIDTH=f"{float(width):.6g}")
            if rise is not None:
                self._bswv(ch, RISE=f"{float(rise):.6g}")
            if fall is not None:
                self._bswv(ch, FALL=f"{float(fall):.6g}")

    def _arb(self, ch, samples, frequency):
        """16-bit signed little-endian samples with C<n>:WVDT, then C<n>:ARWV NAME (Siglent's own example)."""
        data = np.round(samples * 32767).astype("<i2").tobytes()
        self.write_raw(f"C{ch}:WVDT WVNM,PYARB,FREQ,{float(frequency):.12g},AMPL,1,OFST,0,PHASE,0,WAVEDATA,".encode()
                       + data + b"\n")
        time.sleep(0.2)
        self.write(f"C{ch}:ARWV NAME,PYARB")
        self._bswv(ch, WVTP="ARB", FRQ=f"{float(frequency):.12g}")

    def _amplitude(self, ch):
        return number(self._pairs(f"C{ch}:BSWV?").get("AMP", "0")) or 0.0

    def _plain(self, ch):
        self.write(f"C{ch}:BTWV STATE,OFF")
        self.write(f"C{ch}:SWWV STATE,OFF")

    def set_frequency(self, frequency, channel=1):
        self._bswv(self._ch(channel), FRQ=f"{float(frequency):.12g}")

    def set_amplitude(self, vpp, channel=1):
        self._bswv(self._ch(channel), AMP=f"{float(vpp):.6g}")

    def set_offset(self, offset, channel=1):
        self._bswv(self._ch(channel), OFST=f"{float(offset):.6g}")

    def set_phase(self, degrees, channel=1):
        self._bswv(self._ch(channel), PHSE=f"{float(degrees) % 360:.6g}")

    def set_load(self, load, channel=1):
        self.write(f"C{self._ch(channel)}:OUTP LOAD,{'HZ' if is_highz(load) else f'{float(load):g}'}")

    def set_polarity(self, inverted=False, channel=1):
        self.write(f"C{self._ch(channel)}:OUTP PLRT,{'INVT' if inverted else 'NOR'}")

    def _outp(self, ch):
        """'C1:OUTP ON,LOAD,HZ,PLRT,NOR' -> (True, inf)."""
        body = self.query(f"C{ch}:OUTP?").split(" ", 1)[-1].upper().split(",")
        load = body[body.index("LOAD") + 1] if "LOAD" in body else "HZ"
        return body[0].strip() == "ON", math.inf if load.startswith("HZ") else (number(load) or math.inf)

    def output(self, on=True, channel=1):
        ch = self._ch(channel)
        self.write(f"C{ch}:OUTP {'ON' if on else 'OFF'}")
        return self._outp(ch)[0]

    def burst(self, cycles, channel=1, interval=None, external=False, delay=None):
        ch = self._ch(channel)
        B = f"C{ch}:BTWV"
        n = "INF" if (isinstance(cycles, str) or math.isinf(float(cycles))) else str(int(cycles))
        with self.lock:
            self.write(f"C{ch}:SWWV STATE,OFF")
            self.write(f"{B} STATE,ON")                     # must be on before the other burst settings
            self.write(f"{B} GATE_NCYC,NCYC")
            self.write(f"{B} TRSR,{'INT' if interval is not None else 'EXT' if external else 'MAN'}")
            if interval is not None:
                self.write(f"{B} PRD,{float(interval):.6g}")
            self.write(f"{B} TIME,{n}")
            if delay is not None:
                self.write(f"{B} DLAY,{float(delay):.6g}")

    def trigger(self, channel=1):
        ch = self._ch(channel)
        burst_on = "STATE,ON" in self.query(f"C{ch}:BTWV?").upper().replace(" ", "")
        self.write(f"C{ch}:{'BTWV' if burst_on else 'SWWV'} MTRIG")

    def sweep(self, start, stop, time, channel=1, spacing="linear", manual=False):
        ch = self._ch(channel)
        S = f"C{ch}:SWWV"
        with self.lock:
            self.write(f"C{ch}:BTWV STATE,OFF")
            self.write(f"{S} STATE,ON")
            self.write(f"{S} START,{float(start):.12g}")
            self.write(f"{S} STOP,{float(stop):.12g}")
            self.write(f"{S} TIME,{float(time):.6g}")
            self.write(f"{S} SWMD,{'LOG' if str(spacing).lower().startswith('log') else 'LINE'}")
            self.write(f"{S} TRSR,{'MAN' if manual else 'INT'}")

    def state(self, channel=1):
        ch = self._ch(channel)
        p = self._pairs(f"C{ch}:BSWV?")
        on, load = self._outp(ch)
        val = lambda key, default: number(p[key]) if key in p and number(p[key]) is not None else default  # noqa: E731
        return dict(shape=self.SHORT.get(p.get("WVTP", "").upper(), p.get("WVTP", "?")), freq=val("FRQ", 0.0),
                    vpp=val("AMP", 0.0), offset=val("OFST", 0.0), output=on, load=load,
                    symmetry=val("SYM", 50.0), duty=val("DUTY", 50.0))


# ════════════════════════════════════════════════════════════════
# Power supplies
# ════════════════════════════════════════════════════════════════

@register
class SiglentPSU(PowerSupply):
    """Siglent SPD. The SPD3303's CH3 (2.5 / 3.3 / 5 V switch) is not programmable, so 2 outputs."""

    MAKER = r"SIGLENT"
    MODELS = r"^SPD\d"
    CHANNEL_RULES = ((r"^SPD3", 2),)
    SETTLE = 0.05                               # Siglent recommends 10-100 ms between commands

    def initialize(self, reset=False):
        return self                             # no *RST / *CLS / error queue on the SPD

    def errors(self):
        return []

    def select(self, channel):
        self.write(f"INSTrument CH{self._ch(channel)}")

    def set_voltage(self, volts, channel=1):
        self.write(f"CH{self._ch(channel)}:VOLTage {float(volts):.4f}")

    def set_current(self, amps, channel=1):
        self.write(f"CH{self._ch(channel)}:CURRent {float(amps):.4f}")

    def output(self, on=True, channel=1):
        ch = self._ch(channel)
        self.write(f"OUTPut CH{ch},{'ON' if on else 'OFF'}")
        return self.is_on(ch)

    def is_on(self, channel=1):
        """From SYSTem:STATus? (bit 4 = CH1 output, bit 5 = CH2 output)."""
        try:
            bits = int(self.query("SYSTem:STATus?").strip(), 16)
        except ValueError:
            return None
        return bool(bits >> (3 + self._ch(channel)) & 1)

    def measure_voltage(self, channel=1):
        return number(self.query(f"MEASure:VOLTage? CH{self._ch(channel)}"))

    def measure_current(self, channel=1):
        return number(self.query(f"MEASure:CURRent? CH{self._ch(channel)}"))

    def settings(self, channel=1):
        ch = self._ch(channel)
        return number(self.query(f"CH{ch}:VOLTage?")), number(self.query(f"CH{ch}:CURRent?"))
