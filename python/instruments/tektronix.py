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
# instruments/tektronix.py  —  Tektronix oscilloscopes, AFGs, PWS supplies
# ============================================================
"""Tektronix drivers.

    TekScope      MDO3000 / MDO4000, MSO/DPO2000-4000, 3 Series MDO, TBS1000C, TBS2000
                  (MDO3000/4000 programmer manual 077-0510; tested on the station's MDO3024)
    TekScopeNew   2 Series MSO and 4 / 5 / 6 Series MSO (and B models): channel display,
                  measurements and screenshots use the newer command set
    TekScopeOld   TDS1000 / TDS2000 (B, C), TBS1000 / TBS1000B, TPS2000, TDS3000: WFMPre
                  waveform preamble, TRIGger:MAIn
    TekAFG        AFG1000 / AFG2000 / AFG3000 / AFG31000 (AFG2021 manual 077-0587; tested on the AFG2021)
    TekPSU        PWS2000 / PWS4000 single-output supplies
"""

import math
import re

import numpy as np

from .afg import FunctionGenerator, is_highz
from .core import InstrumentError, number, register
from .psu import PowerSupply
from .scope import Scope, acq_word, slope_word


# ════════════════════════════════════════════════════════════════
# Oscilloscopes
# ════════════════════════════════════════════════════════════════

@register
class TekScope(Scope):
    """Tektronix oscilloscope (MDO3000 family command set)."""

    MAKER = r"TEKTRONIX"
    MODELS = r"^(MDO|MSO|DPO|TBS|TDS)"
    RECORD_LENGTHS = (1_000, 10_000, 100_000, 1_000_000, 5_000_000, 10_000_000)
    MEAS = dict(freq="FREQuency", period="PERIod", pk2pk="PK2Pk", amplitude="AMPlitude", mean="MEAN",
                rms="RMS", crms="CRMs", max="MAXimum", min="MINImum", high="HIGH", low="LOW", rise="RISe",
                fall="FALL", pduty="PDUty", nduty="NDUty", pwidth="PWIdth", nwidth="NWIdth",
                povershoot="POVershoot", novershoot="NOVershoot", phase="PHAse", delay="DELay")
    TRIG = "TRIGger:A"                  # trigger command root
    WFM = "WFMOutpre"                   # waveform preamble root

    def initialize(self, reset=False):
        """*CLS (and *RST if reset), headers off so queries return bare values."""
        super().initialize(reset)
        if not hasattr(self, "_old_header"):
            self._old_header = self.query("HEADer?").upper() in ("1", "ON")
        self.write("HEADer OFF")
        return self

    def close(self):
        try:
            if getattr(self, "_old_header", False):
                self.write("HEADer ON")
        except Exception:
            pass
        super().close()

    def errors(self):
        self.query("*ESR?")
        resp = self.query("ALLEv?")
        return [] if resp.startswith("0") or "No events" in resp else [resp]

    # ── acquisition control ─────────────────────────────────────
    def run(self):
        self.write("ACQuire:STOPAfter RUNSTop")
        self.write("ACQuire:STATE RUN")

    def stop(self):
        self.write("ACQuire:STATE STOP")

    def arm_single(self):
        self.stop()
        self.write("ACQuire:STOPAfter SEQuence")
        self.write("ACQuire:STATE RUN")

    def is_running(self):
        return self.query("ACQuire:STATE?").upper() in ("1", "RUN", "ON")

    def force_trigger(self):
        self.write("TRIGger FORCe")

    def autoset(self):
        self.write("AUTOSet EXECute")
        self.wait()

    # ── vertical ────────────────────────────────────────────────
    def _show(self, ch, on):
        self.write(f"SELect:CH{ch} {'ON' if on else 'OFF'}")

    def _shown(self, ch):
        return self.query(f"SELect:CH{ch}?").upper() in ("1", "ON")

    def _probe(self, ch, atten):
        self.write(f"CH{ch}:PRObe:GAIN {1.0 / float(atten):.6g}")

    def _termination(self, ch, ohms):
        self.write(f"CH{ch}:TERmination {'FIFty' if float(ohms) < 1e3 else 'MEG'}")

    def _bandwidth(self, ch, bw):
        self.write(f"CH{ch}:BANdwidth {'FULl' if str(bw).upper().startswith('FUL') else 'TWEnty'}")

    def channel(self, ch, on=True, scale=None, position=None, offset=None, coupling=None, bandwidth=None,
                termination=None, probe=None, invert=None):
        with self.lock:
            self._show(ch, on)
            if not on:
                return
            if coupling is not None:
                self.write(f"CH{ch}:COUPling {str(coupling).upper()}")
            if probe is not None:
                self._probe(ch, probe)
            if termination is not None:
                self._termination(ch, termination)
            if bandwidth is not None:
                self._bandwidth(ch, bandwidth)
            if scale is not None:
                self.write(f"CH{ch}:SCAle {float(scale):.6g}")
            if position is not None:
                self.write(f"CH{ch}:POSition {float(position):.4g}")
            if offset is not None:
                self.write(f"CH{ch}:OFFSet {float(offset):.6g}")
            if invert is not None:
                self.write(f"CH{ch}:INVert {'ON' if invert else 'OFF'}")

    # ── horizontal / trigger / acquisition mode ─────────────────
    def _set_record(self, n):
        self.write(f"HORizontal:RECOrdlength {int(n)}")

    def record_length(self):
        return self.query_int("HORizontal:RECOrdlength?")

    def hscale(self):
        return self._num("HORizontal:SCAle?")

    def timebase(self, scale=None, position=None, record_length=None):
        with self.lock:
            if record_length is not None:
                self._set_record(record_length)
            if scale is not None:
                self.write(f"HORizontal:SCAle {float(scale):.6g}")
            if position is not None:
                self.write(f"HORizontal:POSition {float(position):.4g}")

    def _set_level(self, src, level):
        self.write(f"{self.TRIG}:LEVel:{src} {float(level):.6g}")

    def _level(self, src):
        return self._num(f"{self.TRIG}:LEVel:{src}?")

    def trigger(self, source=None, level=None, slope=None, mode=None, coupling=None):
        T = self.TRIG
        with self.lock:
            self.write(f"{T}:TYPe EDGE")
            if source is not None:
                self.write(f"{T}:EDGE:SOUrce {self.src(source)}")
            if coupling is not None:
                self.write(f"{T}:EDGE:COUPling {str(coupling).upper()}")
            if slope is not None:
                self.write(f"{T}:EDGE:SLOpe {dict(RISE='RISe', FALL='FALL', EITHER='EITher')[slope_word(slope)]}")
            if level is not None:
                self._set_level(self.src(source) if source is not None else self.trigger_source(), level)
            if mode is not None:
                self.write(f"{T}:MODe {'NORMal' if str(mode).upper().startswith('NORM') else 'AUTO'}")

    def trigger_source(self):
        return self.ch_number(self.query(f"{self.TRIG}:EDGE:SOUrce?"))

    def trigger_level_50(self):
        self.write(f"{self.TRIG} SETLevel")

    def acquisition(self, mode="sample", averages=16):
        m = acq_word(mode)
        with self.lock:
            if m == "AVERAGE":
                self.write("ACQuire:MODe AVErage")
                self.write(f"ACQuire:NUMAVg {int(averages)}")
            else:
                self.write(f"ACQuire:MODe {dict(HIRES='HIRes', PEAK='PEAKdetect', SAMPLE='SAMple')[m]}")

    # ── measurements ────────────────────────────────────────────
    def _measure(self, token, src1, src2):
        self.write(f"MEASUrement:IMMed:SOUrce1 {src1}")
        if src2:
            self.write(f"MEASUrement:IMMed:SOUrce2 {src2}")
        self.write(f"MEASUrement:IMMed:TYPe {token}")
        return self._num("MEASUrement:IMMed:VALue?")

    # ── waveform data ───────────────────────────────────────────
    def read_waveform(self, channel=1, points=None, fast=False):
        width = 1 if fast else 2
        P = self.WFM
        with self.lock:
            record = self.record_length()
            n = record if points is None else min(int(points), record)
            self.write(f"DATa:SOUrce {self.src(channel)}")
            self.write("DATa:ENCdg RIBinary")
            self.write(f"DATa:WIDth {width}")
            self.write("DATa:STARt 1")
            self.write(f"DATa:STOP {n}")
            if self.query(f"{P}:PT_Fmt?").upper().startswith("ENV"):
                raise InstrumentError("waveform transfer needs Sample / Average / HiRes mode (not Peak detect)")
            count = self.query_int(f"{P}:NR_Pt?")
            xincr, xzero = self._num(f"{P}:XINcr?"), self._num(f"{P}:XZEro?")
            ymult, yoff, yzero = (self._num(f"{P}:{k}?") for k in ("YMUlt", "YOFf", "YZEro"))
            old = self.h.timeout
            self.h.timeout = max(old, 10000 + n // 50)
            try:
                raw = self.h.query_binary_values("CURVe?", datatype="h" if width == 2 else "b",
                                                 is_big_endian=True, container=np.array)
            finally:
                self.h.timeout = old
        raw = np.asarray(raw, dtype=float)
        if raw.size != count:
            raise InstrumentError(f"expected {count} points on {self.src(channel)}, got {raw.size}")
        return xzero + xincr * np.arange(count), yzero + ymult * (raw - yoff)

    def _read_file(self):
        """Read a binary file the scope sends after HARDCopy / READFile (no block header)."""
        old_t, old_term = self.h.timeout, self.h.read_termination
        self.h.timeout, self.h.read_termination = 30000, None
        try:
            data = self.h.read_raw()
            for _ in range(200):                                    # some interfaces return chunks
                if b"IEND" in data[-16:] or data[:2] == b"BM" and len(data) >= int.from_bytes(data[2:6], "little"):
                    break
                data += self.h.read_raw()
        finally:
            self.h.timeout, self.h.read_termination = old_t, old_term
        return data

    def screenshot(self, path="scope_screen.png"):
        """Save the scope screen as a PNG on this computer (SAVe:IMAGe:FILEFormat PNG + HARDCopy STARt)."""
        with self.lock:
            self.write("SAVe:IMAGe:FILEFormat PNG")
            self.write("SAVe:IMAGe:INKSaver OFF")
            self.write("HARDCopy STARt")
            data = self._read_file()
        return self._save_image(path, data)

    # ── read back the setup ─────────────────────────────────────
    def state(self):
        st = {"channels": {}}
        for ch in range(1, self.channels + 1):
            st["channels"][ch] = dict(on=self._shown(ch), scale=self._num(f"CH{ch}:SCAle?"),
                                      coupling=self.query(f"CH{ch}:COUPling?").upper(),
                                      position=self._num(f"CH{ch}:POSition?") or 0.0)
        st["hscale"] = self.hscale()
        st["record"] = self.record_length()
        st["trig_source"] = self.trigger_source()
        st["trig_slope"] = slope_word(self.query(f"{self.TRIG}:EDGE:SLOpe?"))
        st["trig_mode"] = "NORMAL" if self.query(f"{self.TRIG}:MODe?").upper().startswith("NORM") else "AUTO"
        try:
            st["trig_level"] = self._level(st["trig_source"]) or 0.0
        except Exception:
            st["trig_level"] = 0.0
        st["acq_mode"] = acq_word(self.query("ACQuire:MODe?"))
        st["running"] = self.is_running()
        return st


@register
class TekScopeNew(TekScope):
    """2 Series MSO (MSO22/24) and 4 / 5 / 6 Series MSO (MSO44/46, MSO54/56/58, MSO64/66/68, B and LP models)."""

    MODELS = r"^(MSO2[24]|MSO4[46]|MSO5[468]|MSO6[468]|LPD6)"
    RECORD_LENGTHS = (1_000, 10_000, 100_000, 1_000_000, 10_000_000)
    MEAS = dict(freq="FREQUENCY", period="PERIOD", pk2pk="PK2PK", amplitude="AMPLITUDE", mean="MEAN", rms="RMS",
                max="MAXIMUM", min="MINIMUM", high="TOP", low="BASE", rise="RISETIME", fall="FALLTIME",
                pduty="PDUTY", nduty="NDUTY", pwidth="PWIDTH", nwidth="NWIDTH", povershoot="POVERSHOOT",
                novershoot="NOVERSHOOT", phase="PHASE", delay="DELAY")
    IMAGE_FILE = "C:/Temp.png"

    def _show(self, ch, on):
        self.write(f"DISplay:GLObal:CH{ch}:STATE {'ON' if on else 'OFF'}")

    def _shown(self, ch):
        return self.query(f"DISplay:GLObal:CH{ch}:STATE?").upper() in ("1", "ON")

    def _probe(self, ch, atten):
        self.write(f"CH{ch}:PROBEFunc:EXTAtten {float(atten):.6g}")

    def _termination(self, ch, ohms):
        self.write(f"CH{ch}:TERmination {50 if float(ohms) < 1e3 else 1e6:.6g}")

    def _bandwidth(self, ch, bw):
        self.write(f"CH{ch}:BANdwidth {'FULl' if str(bw).upper().startswith('FUL') else '20.0E6'}")

    def _set_record(self, n):
        self.write("HORizontal:MODE MANual")                # record length is read-only in Auto mode
        self.write(f"HORizontal:MODE:RECOrdlength {int(n)}")

    def _measure(self, token, src1, src2):
        """Measurements are badges (MEAS1, MEAS2, ...): one is added per (type, sources) and reused."""
        slots = self.__dict__.setdefault("_slots", {})         # (type, source1, source2) -> "MEAS3"
        key = (token, src1, src2)
        name = slots.get(key)
        if name is None:
            before = set(re.findall(r"MEAS\d+", self.query("MEASUrement:LIST?").upper()))
            self.write(f"MEASUrement:ADDMEAS {token}")
            self.wait()
            new = sorted(set(re.findall(r"MEAS\d+", self.query("MEASUrement:LIST?").upper())) - before,
                         key=lambda s: int(s[4:]))
            if not new:
                raise InstrumentError(f"{self.model}: could not add a {token} measurement")
            name = slots[key] = new[-1]
            self.write(f"MEASUrement:{name}:SOUrce1 {src1}")
            if src2:
                self.write(f"MEASUrement:{name}:SOUrce2 {src2}")
            self.wait()
        return self._num(f"MEASUrement:{name}:RESUlts:CURRentacq:MEAN?")

    def screenshot(self, path="scope_screen.png"):
        """SAVE:IMAGe to the scope's drive, then FILESystem:READFile (Tek's 4/5/6 Series procedure)."""
        f = self.IMAGE_FILE
        with self.lock:
            self.write(f'SAVE:IMAGe "{f}"')
            self.wait()                                     # the save must finish before reading it
            self.write(f'FILESystem:READFile "{f}"')
            data = self._read_file()
            self.write(f'FILESystem:DELEte "{f}"')
        return self._save_image(path, data)


@register
class TekScopeOld(TekScope):
    """TDS1000 / TDS2000 (B, C), TBS1000 / TBS1000B, TPS2000 and TDS3000 (WFMPre, TRIGger:MAIn)."""

    MODELS = r"^(TDS[123]\d{3}|TPS2\d{3}|TBS1\d{3}(B|-EDU|B-EDU)?$)"
    RECORD_LENGTHS = (2500,)
    WFM = "WFMPre"

    def __init__(self, handle, info=None):
        super().__init__(handle, info)
        self.tds3000 = self.model.startswith("TDS3")
        self.TRIG = "TRIGger:A" if self.tds3000 else "TRIGger:MAIn"
        if self.tds3000:
            self.RECORD_LENGTHS = (500, 10_000)

    def _probe(self, ch, atten):
        self.write(f"CH{ch}:PRObe {float(atten):g}")

    def _termination(self, ch, ohms):
        if not self.tds3000:
            raise InstrumentError(f"{self.model} has no 50 ohm input")
        self.write(f"CH{ch}:IMPedance {'FIFty' if float(ohms) < 1e3 else 'MEG'}")

    def _bandwidth(self, ch, bw):
        full = str(bw).upper().startswith("FUL")
        if self.tds3000:
            self.write(f"CH{ch}:BANdwidth {'FULl' if full else 'TWEnty'}")
        else:
            self.write(f"CH{ch}:BANdwidth {'OFF' if full else 'ON'}")        # ON = 20 MHz limit

    def _set_record(self, n):
        if self.tds3000:
            self.write(f"HORizontal:RECOrdlength {int(n)}")

    def record_length(self):
        return self.query_int("HORizontal:RECOrdlength?") if self.tds3000 else 2500

    def hscale(self):
        return self._num("HORizontal:MAIn:SCAle?")

    def timebase(self, scale=None, position=None, record_length=None):
        with self.lock:
            if record_length is not None:
                self._set_record(record_length)
            if scale is not None:
                self.write(f"HORizontal:MAIn:SCAle {float(scale):.6g}")
            if position is not None:
                self.write(f"HORizontal:MAIn:POSition {self._delay_for(position, scale):.6g}")

    def _set_level(self, src, level):
        self.write(f"{self.TRIG}:LEVel {float(level):.6g}")

    def _level(self, src):
        return self._num(f"{self.TRIG}:LEVel?")

    def acquisition(self, mode="sample", averages=16):
        if acq_word(mode) == "HIRES":
            raise InstrumentError(f"{self.model} has no HiRes mode")
        super().acquisition(mode, averages)

    def _measure(self, token, src1, src2):
        self.write(f"MEASUrement:IMMed:SOUrce {src1}")
        if src2:
            self.write(f"MEASUrement:IMMed:SOUrce2 {src2}")
        self.write(f"MEASUrement:IMMed:TYPe {token}")
        return self._num("MEASUrement:IMMed:VALue?")

    def screenshot(self, path="scope_screen.png"):
        raise InstrumentError(f"screenshot is not supported for the {self.model} in this library")


# ════════════════════════════════════════════════════════════════
# Function generators
# ════════════════════════════════════════════════════════════════

@register
class TekAFG(FunctionGenerator):
    """Tektronix AFG. Channels are numbered from 1 (the AFG2021 has one)."""

    MAKER = r"TEKTRONIX"
    MODELS = r"^AFG"
    ERROR_QUERY = "SYSTem:ERRor:NEXT?"
    ARB_POINTS = (2, 131072)                    # AFG2021 edit memory
    FUNC = dict(sine="SINusoid", square="SQUare", ramp="RAMP", pulse="PULSe", noise="PRNoise", dc="DC",
                arb="EMEMory")
    SHORT = {"SIN": "Sine", "SQU": "Square", "RAMP": "Ramp", "PULS": "Pulse", "DC": "DC", "PRN": "Noise",
             "EMEM": "Arbitrary"}

    def initialize(self, reset=False, outputs_off=True, load="highz"):
        """As FunctionGenerator.initialize, plus amplitude unit Vpp."""
        super().initialize(reset, outputs_off, load)
        for ch in range(1, self.channels + 1):
            self.write(f"SOURce{ch}:VOLTage:UNIT VPP")
        self.check("initialize")
        return self

    def errors(self):
        self.query("*ESR?")                                 # the manual reads *ESR? before SYSTem:ERRor?
        return super().errors()

    def _function(self, ch, shape):
        self.write(f"SOURce{ch}:FUNCtion:SHAPe {self.FUNC[shape]}")

    def _shape_params(self, ch, shape, symmetry=None, duty=None, width=None, rise=None, fall=None):
        S = f"SOURce{ch}"
        if shape == "ramp" and symmetry is not None:
            self.write(f"{S}:FUNCtion:RAMP:SYMMetry {float(symmetry):.4g}")
        if shape == "square" and duty is not None and abs(float(duty) - 50) > 1e-9:
            raise ValueError(f"{self.model}: square is 50 % only; use pulse(duty=...)")
        if shape == "pulse":
            if width is not None:
                self.write(f"{S}:PULSe:HOLD WIDTh")
                self.write(f"{S}:PULSe:WIDTh {float(width):.6g}")
            elif duty is not None:
                self.write(f"{S}:PULSe:HOLD DUTY")
                self.write(f"{S}:PULSe:DCYCle {float(duty):.6g}")
            if rise is not None:
                self.write(f"{S}:PULSe:TRANsition:LEADing {float(rise):.6g}")
            if fall is not None:
                self.write(f"{S}:PULSe:TRANsition:TRAiling {float(fall):.6g}")

    def _arb(self, ch, samples, frequency):
        """Samples go to edit memory (EMEMory) as 14-bit values 0..16382, big endian."""
        codes = np.round((samples + 1.0) / 2.0 * 16382).astype(">u2")
        data = codes.tobytes()
        header = f"#{len(str(len(data)))}{len(data)}".encode()
        self.write(f"DATA:DEFine EMEMory,{samples.size}")
        self.write_raw(b"DATA:DATA EMEMory," + header + data)
        self.check("arbitrary upload")
        self._function(ch, "arb")
        self.set_frequency(frequency, ch)

    def _amplitude(self, ch):
        self.write(f"SOURce{ch}:VOLTage:UNIT VPP")
        return self.query_float(f"SOURce{ch}:VOLTage:AMPLitude?")

    def _plain(self, ch):
        self.write(f"SOURce{ch}:BURSt:STATe OFF")
        self.write(f"SOURce{ch}:FREQuency:MODE FIXed")
        if self.model.startswith(("AFG2", "AFG3")):
            for mod in ("AM", "FM", "PM", "FSKey", "PWM"):
                self.write(f"SOURce{ch}:{mod}:STATe OFF")

    def _load(self, ch):
        imp = number(self.query(f"OUTPut{ch}:IMPedance?"))
        return math.inf if imp is None else imp

    def check_limits(self, vpp, offset, load):
        """AFG2021: 20 mVpp to 20 Vpp and |offset| + vpp/2 <= 10 V into High Z, scaled by
        load / (50 + load) for a finite load. Returns a message or None."""
        if not self.model.startswith("AFG2021"):
            return None
        scale = 1.0 if math.isinf(load) else load / (50.0 + load)
        if not 0.020 * scale <= vpp <= 20.0 * scale:
            return f"amplitude must be {0.020 * scale:.3g} to {20.0 * scale:.3g} Vpp for this load"
        headroom = 10.0 * scale - vpp / 2
        if abs(offset) > headroom:
            return f"offset must be within ±{headroom:.3g} V for {vpp:g} Vpp into this load"
        return None

    def _precheck(self, ch, vpp, offset):
        if self.model.startswith("AFG2021"):
            problem = self.check_limits(vpp, offset, self._load(ch))
            if problem:
                raise ValueError(problem)

    # ── single settings ─────────────────────────────────────────
    def set_frequency(self, frequency, channel=1):
        self.write(f"SOURce{self._ch(channel)}:FREQuency:FIXed {float(frequency):.12g}")

    def set_amplitude(self, vpp, channel=1):
        ch = self._ch(channel)
        self.write(f"SOURce{ch}:VOLTage:UNIT VPP")
        self.write(f"SOURce{ch}:VOLTage:AMPLitude {float(vpp):.6g}")

    def set_offset(self, offset, channel=1):
        self.write(f"SOURce{self._ch(channel)}:VOLTage:OFFSet {float(offset):.6g}")

    def set_high_low(self, high, low, channel=1):
        ch = self._ch(channel)
        with self.lock:
            first, second = (("HIGH", high), ("LOW", low)) \
                if high > self.query_float(f"SOURce{ch}:VOLTage:HIGH?") else (("LOW", low), ("HIGH", high))
            for key, val in (first, second):
                self.write(f"SOURce{ch}:VOLTage:{key} {float(val):.6g}")
            self.check("high / low")

    def set_phase(self, degrees, channel=1):
        self.write(f"SOURce{self._ch(channel)}:PHASe:ADJust {float(degrees):.6g}DEG")   # default unit is rad

    def set_load(self, load, channel=1):
        ch = self._ch(channel)
        self.write(f"OUTPut{ch}:IMPedance {'INFinity' if is_highz(load) else f'{float(load):.6g}'}")

    def set_polarity(self, inverted=False, channel=1):
        self.write(f"OUTPut{self._ch(channel)}:POLarity {'INVerted' if inverted else 'NORMal'}")

    def output(self, on=True, channel=1):
        ch = self._ch(channel)
        self.write(f"OUTPut{ch}:STATe {'ON' if on else 'OFF'}")
        return self.query(f"OUTPut{ch}:STATe?") in ("1", "ON")

    # ── burst / sweep ───────────────────────────────────────────
    def burst(self, cycles, channel=1, interval=None, external=False, delay=None):
        """Each trigger plays `cycles` cycles (1 to 1,000,000, or "inf"); interval 1 us to 500 s."""
        ch = self._ch(channel)
        n = "INFinity" if (isinstance(cycles, str) or math.isinf(float(cycles))) else str(int(cycles))
        with self.lock:
            self.write(f"SOURce{ch}:FREQuency:MODE FIXed")
            self.write(f"SOURce{ch}:BURSt:MODE TRIGgered")
            self.write(f"SOURce{ch}:BURSt:NCYCles {n}")
            if delay is not None:
                self.write(f"SOURce{ch}:BURSt:TDELay {float(delay):.6g}")
            if interval is not None:
                self.write("TRIGger:SEQuence:SOURce TIMer")
                self.write(f"TRIGger:SEQuence:TIMer {float(interval):.6g}")
            else:
                self.write("TRIGger:SEQuence:SOURce EXTernal")     # fires on the EXT input or on trigger()
            self.write(f"SOURce{ch}:BURSt:STATe ON")
            self.check("burst")

    def sweep(self, start, stop, time, channel=1, spacing="linear", manual=False):
        """Sweep time 1 ms to 300 s."""
        ch = self._ch(channel)
        with self.lock:
            self.write(f"SOURce{ch}:BURSt:STATe OFF")
            self.write(f"SOURce{ch}:FREQuency:STARt {float(start):.12g}")
            self.write(f"SOURce{ch}:FREQuency:STOP {float(stop):.12g}")
            self.write(f"SOURce{ch}:SWEep:TIME {float(time):.6g}")
            self.write(f"SOURce{ch}:SWEep:SPACing {'LOGarithmic' if str(spacing).lower().startswith('log') else 'LINear'}")
            self.write(f"SOURce{ch}:SWEep:MODE {'MANual' if manual else 'AUTO'}")
            if manual:
                self.write("TRIGger:SEQuence:SOURce EXTernal")
            self.write(f"SOURce{ch}:FREQuency:MODE SWEep")
            self.check("sweep")

    # ── read back ───────────────────────────────────────────────
    def state(self, channel=1):
        ch = self._ch(channel)
        shape = self.query(f"SOURce{ch}:FUNCtion:SHAPe?").upper()
        st = dict(shape=self.SHORT.get(shape, shape), freq=self.query_float(f"SOURce{ch}:FREQuency:FIXed?"),
                  vpp=self._amplitude(ch), offset=self.query_float(f"SOURce{ch}:VOLTage:OFFSet?"),
                  output=self.query(f"OUTPut{ch}:STATe?") in ("1", "ON"), load=self._load(ch))
        for key, cmd in (("symmetry", f"SOURce{ch}:FUNCtion:RAMP:SYMMetry?"), ("duty", f"SOURce{ch}:PULSe:DCYCle?")):
            try:
                st[key] = self.query_float(cmd)
            except Exception:
                st[key] = 50.0
        self.errors()                                       # drain anything an unsupported query left
        return st


# ════════════════════════════════════════════════════════════════
# Power supplies
# ════════════════════════════════════════════════════════════════

@register
class TekPSU(PowerSupply):
    """Tektronix PWS2000 / PWS4000 (one output, SCPI)."""

    MAKER = r"TEKTRONIX"
    MODELS = r"^PWS[24]\d{3}"

    def initialize(self, reset=False):
        self.write("SYSTem:REMote")
        return super().initialize(reset)

