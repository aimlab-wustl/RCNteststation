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
"""Device workers for the station GUI.

All hardware calls go through the existing drivers in ../hardware. Two worker
threads own the hardware so the window never blocks:

  STMWorker  -- everything on the STM32 USB port (DAC80508 writes, ADS131A04
                frames, STM32 ADC, STM32 DIO). The drivers share one serial
                port singleton, so these calls must stay in one thread.
  NIWorker   -- everything on the NI USB-6212 (AI, AO, DIO).

Each worker runs a loop at the update rate. Every tick it
  1. writes stimulus channels whose target value changed (DC or waveform),
  2. reads the selected acquisition channels (if acquisition is running),
  3. runs queued one-off commands (DIO writes, OSR changes, ...) as they arrive.
Results go back to the GUI through `backend.events` (a queue).
"""

import concurrent.futures
import contextlib
import io
import os
import queue
import sys
import threading
import time

import numpy as np

from waveforms import WaveSpec

PROJECT_ROOT = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
if PROJECT_ROOT not in sys.path:
    sys.path.insert(0, PROJECT_ROOT)

perf = time.perf_counter

ADS_OSR_CHOICES = (4096, 2048, 1024, 512, 400, 256, 128, 64, 32)
NI_MODES = ("Polled", "Hardware-timed")
SET_SUFFIX = " (set)"            # trace name suffix for commanded DAC / AO values
DAC_CONTROLLERS = ("STM32", "NI DAQ")       # set by the shunt jumper on the board
KIND_DEVICE = {"stm_dac": "STM32", "ni_dac": "NI", "ni_ao": "NI"}
TIA_KEY = "TIA B"                # Amp B current (uA), ADS131A04 chip 2 CH4
TIA_RANGES = ("B_20K", "B_200K", "B_2M")


# ════════════════════════════════════════════════════════════════
# Console capture: driver print() output goes to the GUI log
# ════════════════════════════════════════════════════════════════

_tl = threading.local()


@contextlib.contextmanager
def quiet():
    """Silence print() from the current thread only (used for waveform writes,
    which would otherwise print one line per DAC update)."""
    prev = getattr(_tl, "quiet", False)
    _tl.quiet = True
    try:
        yield
    finally:
        _tl.quiet = prev


class _Tee(io.TextIOBase):
    def __init__(self, original, sink, tag):
        self.original, self.sink, self.tag = original, sink, tag
        self._partial = {}

    def write(self, s):
        if getattr(_tl, "quiet", False):
            return len(s)
        if self.original is not None:
            try:
                self.original.write(s)
            except Exception:
                pass
        key = threading.get_ident()
        *lines, rest = (self._partial.get(key, "") + s).split("\n")
        self._partial[key] = rest
        for line in lines:
            if line.strip():
                self.sink(line.rstrip(), self.tag)
        return len(s)

    def flush(self):
        if self.original is not None:
            try:
                self.original.flush()
            except Exception:
                pass


# ════════════════════════════════════════════════════════════════
# Stimulus channels (STM32 DAC80508 outputs and NI AO)
# ════════════════════════════════════════════════════════════════

class StimulusChannel:
    """Target output for one DAC / AO channel. The GUI changes `spec`; the
    owning worker writes the hardware whenever the target value changes."""

    def __init__(self, key, kind, a, b, vmin, vmax):
        self.key = key                # "DAC 1_1" or "AO0"
        self.kind = kind              # "stm_dac", "ni_dac" (DAC80508 via NI DIO SPI) or "ni_ao"
        self.a, self.b = a, b         # (chip, ch) for DAC, (ao index, None) for AO
        self.vmin, self.vmax = vmin, vmax
        self.spec = WaveSpec()
        self.version = 1              # bumped on every spec change (forces a write)
        self.written_version = 0
        self.last_written = None      # last value written to hardware (V)
        self.last_error = None
        self.failed_value = None
        self.show = True              # plot the commanded value
        self.remove_pending = False

    def clamp(self, v):
        return min(max(v, self.vmin), self.vmax)


def dac_key(chip, ch):
    return f"DAC {chip}_{ch}"


def ao_key(n):
    return f"AO{n}"


# ════════════════════════════════════════════════════════════════
# Worker base class
# ════════════════════════════════════════════════════════════════

class Worker(threading.Thread):
    device = "?"
    stim_kinds = ()

    def __init__(self, backend):
        super().__init__(daemon=True, name=f"{self.device}-worker")
        self.b = backend
        self.cmdq = queue.Queue()
        self._stopping = False
        self.connected = False
        self._acc = {}                 # timing stats: name -> [sum_s, count]
        self._ticks = 0
        self._errors_in_row = 0
        self._last_dio_read = 0.0

    # ── called from the GUI thread ──────────────────────────────
    def call(self, method, *args):
        """Queue `self.<method>(*args)` to run in the worker thread."""
        self.cmdq.put((method, args))

    def stop(self):
        """Finish queued commands, then close the device and exit."""
        self.cmdq.put(("_request_stop", ()))

    # ── worker thread ───────────────────────────────────────────
    def _request_stop(self):
        self._stopping = True

    def _exec(self, fn, fut):
        """Run fn(self) here, in the device thread, for StationBackend.run_on()."""
        if not fut.set_running_or_notify_cancel():
            return
        try:
            fut.set_result(fn(self))
        except BaseException as exc:
            fut.set_exception(exc)

    def _timed(self, name, fn, *args, **kw):
        t_a = perf()
        out = fn(*args, **kw)
        t_b = perf()
        acc = self._acc.setdefault(name, [0.0, 0])
        acc[0] += t_b - t_a
        acc[1] += 1
        return 0.5 * (t_a + t_b), out

    def _run_command(self, item):
        method, args = item
        try:
            getattr(self, method)(*args)
        except Exception as exc:
            self.b.log(f"[{self.device}] {method}{args} failed: {exc}", "error")

    def run(self):
        try:
            self.open()
        except Exception as exc:
            self.b.log(f"[{self.device}] connect failed: {type(exc).__name__}: {exc}", "error")
            self._safe_close()
            self.b.emit("connected", self.device, False, str(exc))
            return
        self.connected = True
        self.b.emit("connected", self.device, True, self.describe())

        next_tick = perf()
        last_stats = perf()
        while not self._stopping:
            now = perf()
            if now >= next_tick:
                t_a = perf()
                try:
                    self.tick(now)
                    self._errors_in_row = 0
                except Exception as exc:
                    self._errors_in_row += 1
                    self.b.log(f"[{self.device}] {type(exc).__name__}: {exc}", "error")
                    if self._errors_in_row >= 5:
                        self.b.log(f"[{self.device}] 5 errors in a row -- disconnecting", "error")
                        break
                acc = self._acc.setdefault("loop", [0.0, 0])
                acc[0] += perf() - t_a
                acc[1] += 1
                self._ticks += 1
                next_tick = max(next_tick + self.b.update_period, perf())   # late: skip, never burst
            if perf() - last_stats >= 1.0:
                self._emit_stats(perf() - last_stats)
                last_stats = perf()
            try:
                item = self.cmdq.get(timeout=max(0.0, min(next_tick - perf(), 0.2)))
            except queue.Empty:
                continue
            self._run_command(item)
            while not self.cmdq.empty() and not self._stopping:   # drain the rest now
                self._run_command(self.cmdq.get_nowait())

        self._safe_close()
        self.connected = False
        for ch in self.b.stimuli_snapshot(self.stim_kinds):
            ch.written_version = 0          # rewrite on the next connect
        self.b.emit("connected", self.device, False, "disconnected")

    def _emit_stats(self, dt):
        stats = {"rate_hz": self._ticks / dt, "target_hz": 1.0 / self.b.update_period}
        for name, (s, n) in self._acc.items():
            if n:
                stats[name + "_ms"] = 1e3 * s / n
        self._acc.clear()
        self._ticks = 0
        self.b.emit("stats", self.device, stats)

    def _safe_close(self):
        try:
            self.close_device()
        except Exception as exc:
            self.b.log(f"[{self.device}] close: {exc}", "error")

    # ── shared stimulus logic ───────────────────────────────────
    def _update_outputs(self, now):
        acquiring = self.b.acquiring.is_set()
        for ch in self.b.stimuli_snapshot(self.stim_kinds):
            with self.b.lock:
                spec, version = ch.spec, ch.version
            v = ch.clamp(spec.value(now))
            prev = ch.last_written
            changed = ch.written_version != version or prev is None or abs(v - prev) >= 5e-5
            rejected_before = (ch.written_version == version and ch.failed_value is not None
                               and abs(v - ch.failed_value) < 5e-5)
            if changed and not rejected_before:
                try:
                    with quiet():
                        t_mid, ok = self._timed("write", self.write_output, ch, v)
                    if ch.kind == "ni_dac":       # bit-banged SPI: DAC updates at the final CSn edge
                        t_mid = perf()
                except Exception as exc:          # link problem: let tick() count the error
                    ch.last_error = f"{type(exc).__name__}: {exc}"
                    ch.written_version = version
                    raise
                if ok is False:                   # firmware answered ERR: don't retry this value
                    if ch.written_version != version:
                        self.b.log(f"[{self.device}] {ch.key}: write of {v:.4f} V rejected", "error")
                    ch.last_error = "write rejected"
                    ch.failed_value = v
                else:
                    ch.last_error = ch.failed_value = None
                    ch.last_written = v
                    if acquiring and prev is not None:
                        self.b.emit_point(ch.key + SET_SUFFIX, t_mid, prev)   # vertical edge
                ch.written_version = version
            if ch.remove_pending and ch.written_version == version:
                self.b.finish_remove(ch)
                continue
            if acquiring and ch.last_written is not None:     # recorded even when not plotted
                self.b.emit_point(ch.key + SET_SUFFIX, perf(), ch.last_written)

    # ── implemented by subclasses ───────────────────────────────
    def open(self): ...
    def close_device(self): ...
    def tick(self, now): ...
    def write_output(self, ch, v): ...
    def describe(self): return self.device


# ════════════════════════════════════════════════════════════════
# STM32 worker: DAC80508, ADS131A04, STM32 ADC, STM32 DIO
# ════════════════════════════════════════════════════════════════

class STMWorker(Worker):
    device = "STM32"
    stim_kinds = ("stm_dac",)

    def __init__(self, backend, port, zero_dacs):
        super().__init__(backend)
        self.port = port
        self.zero_dacs = zero_dacs
        self.cdc = self.ads = self.adc = self.dio = self.dac = None
        self.tia = None

    def describe(self):
        return f"STM32 on {self.port}"

    def open(self):
        from hardware import cdc_serial
        from hardware import stm_dac80508
        from hardware.ads131a04 import ADS131
        from hardware.stm_adc import STMADC
        from hardware.stm_dio import STMDIO
        self.cdc = cdc_serial
        cdc_serial.open_port(self.port)
        self.ads = ADS131(port=self.port)          # pings the board
        self.adc = STMADC(port=self.port)
        self.dio = STMDIO(port=self.port)
        self.dac = stm_dac80508
        if self.zero_dacs:
            self.dac.initialize()                   # DAC_CLEAR: all 40 outputs 0 V
        for chip, osr in self.b.ads_osr.items():
            self.ads.set_osr(chip, osr)
        if self.b.ads_cal_file:
            self.ads.load_cal(self.b.ads_cal_file)
        self.dio_read()

    def close_device(self):
        if self.cdc is not None:
            self.cdc.close_port()

    def write_output(self, ch, v):
        return self.dac.set_voltage(ch.a, ch.b, v)

    def tick(self, now):
        self._update_outputs(now)
        b = self.b
        if b.acquiring.is_set():
            sel = b.selected
            for chip in (1, 2):
                chans = [c for c in (1, 2, 3, 4) if f"ADS C{chip}CH{c}" in sel]
                if chans:
                    t_mid, frame = self._timed("ads", self.ads.read_frame, chip)
                    for c in chans:
                        b.emit_point(f"ADS C{chip}CH{c}", t_mid, frame[c])
            if TIA_KEY in sel:
                self._read_tia()
            pa = [c for c in (1, 2, 3, 4) if f"STM PA{c}" in sel]
            if len(pa) == 1:
                t_mid, v = self._timed("stmadc", self.adc.read_single, pa[0])
                b.emit_point(f"STM PA{pa[0]}", t_mid, v)
            elif pa:
                t_mid, d = self._timed("stmadc", self.adc.read_single, "ALL")
                for c in pa:
                    b.emit_point(f"STM PA{c}", t_mid, d[c])
        if b.dio_autoread["STM32"] and now - self._last_dio_read >= 1.0:
            self.dio_read()

    # ── commands (queued from the GUI) ──────────────────────────
    def dio_read(self):
        self._last_dio_read = perf()
        self.b.emit("dio", "STM32", self.dio.read_all())

    def dio_write(self, pin, state):
        self.dio.write(pin, state)
        self.b.emit("dio", "STM32", {pin: int(bool(state))})

    def dio_direction(self, pin, direction):
        self.dio.set_direction(pin, direction)
        self.dio_read()

    def dio_all_low(self):
        for pin in self.b.stm_out_pins():
            self.dio.write(pin, 0)
        self.dio_read()

    def set_osr(self, chip, osr):
        self.ads.set_osr(chip, osr)

    def load_cal(self, path):
        self.ads.load_cal(path)

    def clear_cal(self):
        self.ads.clear_cal()

    def zero_outputs(self):
        if self.b.dac_controller == "STM32":
            self.dac.clear_all()
            for ch in self.b.stimuli_snapshot(self.stim_kinds):
                ch.last_written = 0.0

    # ── TIA (Amp B via hardware/tia.py) ─────────────────────────
    def _read_tia(self):
        if self.tia is None:
            try:
                from hardware.tia import TIA
                self.tia = TIA(cal_file=self.b.tia_cal_file) if self.b.tia_cal_file else TIA()
                if self.b.tia_range != self.tia.range:
                    self.tia.set_range(self.b.tia_range)
                self._emit_tia_osr()
            except Exception as exc:
                self.tia = None
                self.b.selected = self.b.selected - {TIA_KEY}
                self.b.emit("deselect", TIA_KEY)
                self.b.log(f"[TIA] could not start: {exc}", "error")
                return
        t_mid, i_ua = self._timed("tia", self.tia.read)
        self.b.emit_point(TIA_KEY, t_mid, i_ua)

    def _emit_tia_osr(self):
        from hardware.tia import _RANGES
        osr = _RANGES[self.tia.range][3]
        self.b.ads_osr[2] = osr
        self.b.emit("osr", 2, osr)

    def set_tia_range(self, label):
        if self.tia is not None:
            self.tia.set_range(label)
            self._emit_tia_osr()


# ════════════════════════════════════════════════════════════════
# NI worker: USB-6212 AI, AO, DIO
# ════════════════════════════════════════════════════════════════

class NIWorker(Worker):
    device = "NI"
    stim_kinds = ("ni_ao", "ni_dac")

    def __init__(self, backend, dev_name):
        super().__init__(backend)
        self.dev = dev_name
        self.ai = self.ao = self.dio = None
        self.nidac = None              # hardware/dac_dac80508.py (bit-banged SPI on port0)
        self.dac_ready = False
        self.out_lines = {}            # NI DIO line -> value, for lines set to OUT
        self.do_session = None
        self.stream = None
        self.stream_cfg = None

    def describe(self):
        return f"NI {self.dev}"

    def open(self):
        from hardware import device as ni_device, ai, ao, dio
        if not ni_device.verify_device(self.dev):
            raise RuntimeError(f"NI device '{self.dev}' not found (check NI MAX)")
        self.ai, self.ao, self.dio = ai, ao, dio
        self.dio_read()

    def close_device(self):
        self._stream_stop()
        self._dac_release(zero=False)
        if self.do_session is not None:
            self.do_session.close()
            self.do_session = None

    def write_output(self, ch, v):
        if ch.kind == "ni_ao":
            self.ao.write_single(ch.a, v, device=self.dev)
            return True
        if not self.dac_ready:
            self._dac_init()
        return self.nidac.set_voltage(ch.a, ch.b, v)

    # ── DAC80508 through the NI DAQ (jumper on NI) ──────────────
    def _dac_init(self):
        from hardware import dac_dac80508
        self.nidac = dac_dac80508
        reserved = self.b.ni_dac_lines()
        if any(x in self.out_lines for x in reserved):        # free SDI/SCK/CSn for the SPI task
            for x in reserved:
                self.out_lines.pop(x, None)
            self._rebuild_outputs()
        ref = "external ADR4525" if self.b.dac_ext_ref else "internal"
        self.b.log(f"[NI] DAC80508 chain init through NI {self.dev} (reference: {ref}) -- all 40 outputs reset to 0 V")
        self.nidac.initialize(device=self.dev, use_external_ref=self.b.dac_ext_ref)
        self.dac_ready = True
        for ch in self.b.stimuli_snapshot(("ni_dac",)):
            ch.written_version = 0                             # rewrite everything after the reset

    def _dac_release(self, zero):
        if not self.dac_ready or self.nidac is None:
            return
        if zero:
            self.nidac.clear_all()                             # 0 V on all 40, closes the task
        else:
            bus = getattr(self.nidac, "_bus", None)            # close the SPI task, keep outputs
            if bus is not None:
                bus.close()
                self.nidac._bus = None
        self.dac_ready = False

    def dac_reinit(self):
        """Reference setting changed: run initialize() again before the next DAC write."""
        if self.dac_ready:
            self._dac_release(zero=False)
            for ch in self.b.stimuli_snapshot(("ni_dac",)):
                ch.written_version = 0

    def tick(self, now):
        if self.dac_ready and self.b.dac_controller != "NI DAQ":
            self._dac_release(zero=False)
            self.b.log("[NI] DAC80508 SPI task closed (controller switched to STM32)")
        self._update_outputs(now)
        b = self.b
        chans = [c for c in range(8) if f"NI ai{c}" in b.selected] if b.acquiring.is_set() else []
        if b.ni_mode == "Hardware-timed" and chans:
            cfg = (tuple(chans), float(b.ni_rate))
            if cfg != self.stream_cfg:
                self._stream_stop()
                self._stream_start(*cfg)
            self._stream_read()
        else:
            self._stream_stop()
            if chans:
                t_mid, vals = self._timed("ai", self.ai.read_single, chans, device=self.dev)
                for c, v in zip(chans, vals):
                    b.emit_point(f"NI ai{c}", t_mid, v)
        if b.dio_autoread["NI"] and now - self._last_dio_read >= 1.0:
            self.dio_read()

    # ── hardware-timed AI ───────────────────────────────────────
    def _stream_start(self, chans, rate):
        import nidaqmx
        from nidaqmx.constants import AcquisitionType
        from config import AI_VOLTAGE_RANGE
        task = nidaqmx.Task()
        try:
            task.ai_channels.add_ai_voltage_chan(
                ", ".join(f"{self.dev}/ai{c}" for c in chans),
                min_val=AI_VOLTAGE_RANGE[0], max_val=AI_VOLTAGE_RANGE[1],
                terminal_config=self.ai._terminal_config())
            task.timing.cfg_samp_clk_timing(
                rate=rate, sample_mode=AcquisitionType.CONTINUOUS,
                samps_per_chan=int(max(10 * rate, 1000)))      # 10 s host buffer
            task.start()
        except Exception:
            task.close()
            raise
        self.stream, self.stream_cfg = task, (tuple(chans), rate)
        self.stream_t0, self.stream_n = perf(), 0
        self.b.log(f"[NI] hardware-timed AI started: ai{list(chans)} at {rate:g} S/s per channel")

    def _stream_read(self):
        from nidaqmx.constants import READ_ALL_AVAILABLE
        chans, rate = self.stream_cfg
        t_mid, data = self._timed("ai", self.stream.read,
                                  number_of_samples_per_channel=READ_ALL_AVAILABLE)
        arr = np.asarray(data, dtype=float).reshape(len(chans), -1)
        n = arr.shape[1]
        if n == 0:
            return
        t = self.stream_t0 + (self.stream_n + np.arange(n)) / rate
        self.stream_n += n
        for i, c in enumerate(chans):
            self.b.emit_block(f"NI ai{c}", t, arr[i])

    def _stream_stop(self):
        if self.stream is not None:
            try:
                self.stream.stop()
                self.stream.close()
            finally:
                self.stream, self.stream_cfg = None, None
                self.b.log("[NI] hardware-timed AI stopped")

    # ── commands (queued from the GUI) ──────────────────────────
    def _rebuild_outputs(self):
        if self.do_session is not None:
            self.do_session.close()
            self.do_session = None
        if self.out_lines:
            lines = sorted(self.out_lines)
            session = self.dio.DIOOutputSession(lines, [self.out_lines[x] for x in lines],
                                                device=self.dev)
            session.__enter__()             # keeps the OUT lines driven until closed
            self.do_session = session

    def dio_direction(self, line, direction, value=False):
        if self.b.dac_controller == "NI DAQ" and line in self.b.ni_dac_lines():
            raise RuntimeError(f"line{line} is used by the DAC80508 SPI bus (controller = NI DAQ)")
        if direction == "OUT":
            self.out_lines[line] = bool(value)
        else:
            self.out_lines.pop(line, None)
        self._rebuild_outputs()
        self.dio_read()

    def dio_write(self, line, value):
        if line not in self.out_lines:
            raise RuntimeError(f"line{line} is an input -- set it to OUT first")
        self.out_lines[line] = bool(value)
        self.do_session.set_line(line, bool(value))
        self.b.emit("dio", "NI", {line: int(bool(value))})

    def dio_all_low(self):
        for line in self.out_lines:
            self.out_lines[line] = False
        self._rebuild_outputs()
        self.dio_read()

    def dio_read(self):
        self._last_dio_read = perf()
        busy = self.b.ni_dac_lines() if self.dac_ready else []
        inputs = [x for x in self.b.ni_dio_lines if x not in self.out_lines and x not in busy]
        state = {x: int(v) for x, v in self.out_lines.items()}
        if inputs:
            vals = self.dio.get_port(inputs, device=self.dev)
            state.update({x: int(bool(v)) for x, v in zip(inputs, vals)})
        self.b.emit("dio", "NI", state)

    def zero_outputs(self):
        from config import AO_CHANNELS, AO_VOLTAGE_RANGE
        lo = AO_VOLTAGE_RANGE[0]
        for n in AO_CHANNELS:
            self.ao.write_single(n, lo, device=self.dev)
        if self.dac_ready:
            self._dac_release(zero=True)                       # next write re-initializes
        for ch in self.b.stimuli_snapshot(self.stim_kinds):
            ch.last_written = lo if ch.kind == "ni_ao" else 0.0


# ════════════════════════════════════════════════════════════════
# Backend facade used by the GUI
# ════════════════════════════════════════════════════════════════

class StationBackend:
    def __init__(self, stm_dio_out=(), ni_dio_lines=()):
        self.events = queue.Queue()
        self.lock = threading.RLock()
        self._base = (perf(), 0)                 # (time zero of plot/CSV, epoch)
        self.acquiring = threading.Event()
        self.update_period = 0.05                # s  (20 Hz)
        self.selected = frozenset()              # acquisition traces to read
        self.ni_mode = "Polled"
        self.ni_rate = 1000.0
        self.ads_osr = {1: 4096, 2: 4096}
        self.ads_cal_file = None
        self.dac_controller = "STM32"            # who drives the DAC80508 chain (board jumper)
        self.dac_ext_ref = False                 # NI path: True = external ADR4525 reference
        self.tia_range = "B_20K"
        self.tia_cal_file = None                 # None = hardware/tia.py default (python/tia_cal.json)
        self.dio_autoread = {"STM32": False, "NI": False}
        self.stm_dio_out = dict.fromkeys(stm_dio_out, "OUT")   # pin -> "OUT"/"IN"
        self.ni_dio_lines = list(ni_dio_lines)
        self.stimuli = {}
        self.workers = {"STM32": None, "NI": None}

    # ── events / logging ────────────────────────────────────────
    def emit(self, *event):
        self.events.put(event)

    def log(self, text, tag="gui"):
        self.events.put(("log", text, tag))

    @property
    def t0(self):
        return self._base[0]

    @property
    def epoch(self):
        """Bumped by reset_clock(); the GUI drops data stamped with an older epoch."""
        return self._base[1]

    def emit_point(self, key, t_perf, v):
        t0, epoch = self._base
        self.events.put(("pt", key, t_perf - t0, float(v), epoch))

    def emit_block(self, key, t_perf, v):
        t0, epoch = self._base
        self.events.put(("block", key, np.asarray(t_perf) - t0, np.asarray(v, float), epoch))

    def capture_console(self):
        sys.stdout = _Tee(sys.__stdout__, self.log, "driver")
        sys.stderr = _Tee(sys.__stderr__, self.log, "error")

    # ── connections ─────────────────────────────────────────────
    def connected(self, device):
        w = self.workers[device]
        return w is not None and w.is_alive() and w.connected

    def connect_stm(self, port, zero_dacs=True):
        self._start(STMWorker(self, port, zero_dacs))

    def connect_ni(self, dev_name):
        self._start(NIWorker(self, dev_name))

    def _start(self, worker):
        old = self.workers[worker.device]
        if old is not None and old.is_alive():
            return
        self.workers[worker.device] = worker
        worker.start()

    def disconnect(self, device):
        w = self.workers[device]
        if w is not None and w.is_alive():
            w.stop()

    def run_on(self, device, fn, timeout=120.0):
        """Run fn(worker) in that device's thread and wait for the result (raises its error).
        Used by tools such as the Bode window, so they share the open device with the GUI."""
        w = self.workers[device]
        if w is None or not w.is_alive() or not w.connected:
            raise RuntimeError(f"{device} is not connected")
        fut = concurrent.futures.Future()
        w.cmdq.put(("_exec", (fn, fut)))
        deadline = time.monotonic() + timeout
        while True:
            try:
                return fut.result(0.5)
            except concurrent.futures.TimeoutError:
                if fut.done():                   # fn itself raised a TimeoutError
                    raise
                if not w.is_alive():
                    raise RuntimeError(f"{device} disconnected")
                if time.monotonic() > deadline:
                    fut.cancel()
                    raise

    def call(self, device, method, *args):
        w = self.workers[device]
        if w is None or not w.is_alive():
            self.log(f"[{device}] not connected", "error")
            return False
        w.call(method, *args)
        return True

    def shutdown(self, zero_outputs, timeout=4.0):
        for device, w in self.workers.items():
            if w is not None and w.is_alive():
                if zero_outputs:
                    w.call("zero_outputs")
                w.stop()
        deadline = perf() + timeout
        for w in self.workers.values():
            if w is not None:
                w.join(max(0.0, deadline - perf()))

    # ── stimulus channels ───────────────────────────────────────
    def ni_dac_lines(self):
        from config import DAC80508_PIN_SDI, DAC80508_PIN_SCK, DAC80508_PIN_CSN
        return [DAC80508_PIN_SDI, DAC80508_PIN_SCK, DAC80508_PIN_CSN]

    def dac_kind(self):
        return "stm_dac" if self.dac_controller == "STM32" else "ni_dac"

    def set_dac_controller(self, controller):
        """Move every DAC80508 channel to the other controller. Outputs are
        rewritten through the new path on its next update."""
        with self.lock:
            self.dac_controller = controller
            kind = self.dac_kind()
            for ch in self.stimuli.values():
                if ch.kind in ("stm_dac", "ni_dac"):
                    ch.kind = kind
                    ch.last_written = None
                    ch.written_version = 0
                    ch.last_error = ch.failed_value = None

    def add_stimulus(self, kind, a, b=None):
        if kind == "dac":
            kind = self.dac_kind()
        if kind in ("stm_dac", "ni_dac"):
            from config import DAC80508_VMIN, DAC80508_VMAX
            key, lo, hi = dac_key(a, b), DAC80508_VMIN, DAC80508_VMAX
        else:
            from config import AO_VOLTAGE_RANGE
            key, (lo, hi) = ao_key(a), AO_VOLTAGE_RANGE
        with self.lock:
            if key in self.stimuli:
                return None
            ch = StimulusChannel(key, kind, a, b, float(lo), float(hi))
            self.stimuli[key] = ch
        return ch

    def set_spec(self, key, spec):
        with self.lock:
            ch = self.stimuli[key]
            ch.spec = spec
            ch.version += 1

    def remove_stimulus(self, key):
        """Set the output to 0 V, then forget the channel."""
        with self.lock:
            ch = self.stimuli.get(key)
            if ch is None:
                return
            if not self.connected(KIND_DEVICE[ch.kind]) or ch.last_written is None:
                del self.stimuli[key]
                return
            ch.spec = WaveSpec(level=ch.vmin)
            ch.version += 1
            ch.remove_pending = True

    def finish_remove(self, ch):
        with self.lock:
            self.stimuli.pop(ch.key, None)

    def stimuli_snapshot(self, kinds=None):
        with self.lock:
            return [c for c in self.stimuli.values() if kinds is None or c.kind in kinds]

    def zero_all_outputs(self):
        """All DAC80508 outputs (DAC_CLEAR) and NI AO to 0 V; waveforms stop."""
        with self.lock:
            for ch in self.stimuli.values():
                ch.spec = WaveSpec(level=ch.vmin)
                ch.version += 1
        for device, w in self.workers.items():
            if w is not None and w.is_alive():
                w.call("zero_outputs")

    def stm_out_pins(self):
        return [p for p, d in self.stm_dio_out.items() if d == "OUT"]

    # ── acquisition ─────────────────────────────────────────────
    def start(self, reset_clock):
        if reset_clock:
            self.reset_clock()
        self.acquiring.set()

    def stop(self):
        self.acquiring.clear()

    def reset_clock(self):
        self._base = (perf(), self._base[1] + 1)
