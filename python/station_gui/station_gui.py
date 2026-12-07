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
"""Test station control GUI (Tkinter + Matplotlib).

Stimulus:    any DAC80508 channel (STM32) or NI AO channel; DC or a slow
             software-timed shape (sine, square, triangle, ramp, steps).
Acquisition: ADS131A04 (2 chips x 4 ch), STM32 ADC (PA1-PA4), NI AI (ai0-ai7,
             polled or hardware-timed).
Digital I/O: STM32 PD pins and NI port0 lines.
Live plot, save plot (PNG/PDF/SVG), save data (CSV).

Run with:  python run_station_gui.py
"""

import csv
import json
import os
import queue
import time
from datetime import datetime
import tkinter as tk
from tkinter import ttk, filedialog, messagebox

import numpy as np
import matplotlib
matplotlib.use("TkAgg")
from matplotlib.figure import Figure
from matplotlib.backends.backend_tkagg import FigureCanvasTkAgg, NavigationToolbar2Tk

import backend as bk
from backend import (StationBackend, SET_SUFFIX, ADS_OSR_CHOICES, NI_MODES, DAC_CONTROLLERS,
                     KIND_DEVICE, TIA_KEY, TIA_RANGES)
from waveforms import WaveSpec, MODES, parse_steps

# ════════════════════════════════════════════════════════════════
# Settings -- edit here
# ════════════════════════════════════════════════════════════════
STM_DIO_FIXED_OUT = list(range(8))          # PD0-PD7: outputs only
STM_DIO_BIDIR = [8, 9, 12, 13, 14, 15]       # direction selectable
NI_DIO_LINES = list(range(8))                # lines of config.DIO_PORT shown
DEFAULT_UPDATE_HZ = 20                       # stimulus update + polled sampling rate
PLOT_REFRESH_MS = 200
MAX_PLOT_POINTS = 4000                       # per trace, after min/max decimation
RESULTS_DIR = os.path.join(bk.PROJECT_ROOT, "results", "station_gui")
SETTINGS_FILE = os.path.join(os.path.dirname(os.path.abspath(__file__)), "station_gui_settings.json")

ADS_KEYS = [f"ADS C{c}CH{n}" for c in (1, 2) for n in (1, 2, 3, 4)]
STM_ADC_KEYS = [f"STM PA{n}" for n in (1, 2, 3, 4)]
NI_AI_KEYS = [f"NI ai{n}" for n in range(8)]
TIA_RANGE_TEXT = {"B_20K": "B_20K  ±100 µA", "B_200K": "B_200K  ±10 µA", "B_2M": "B_2M  ±1 µA"}
NI_REF_CHOICES = ("Internal 2.5 V", "External ADR4525")
KIND_TEXT = {"stm_dac": "DAC80508 via STM32", "ni_dac": "DAC80508 via NI DAQ", "ni_ao": "NI USB-6212 AO"}


EXTRA_UNITS = {}                 # external traces (instruments window): key -> unit


def unit_of(key):
    return EXTRA_UNITS.get(key) or ("µA" if key == TIA_KEY else "V")

BG, PANEL, ACCENT, TEXT, MUTED, DANGER = "#eef2f5", "#ffffff", "#287c62", "#1c2a37", "#667687", "#b4473a"
FONT = "Segoe UI"
TRACE_COLORS = ["#1f77b4", "#ff7f0e", "#2ca02c", "#d62728", "#9467bd", "#8c564b",
                "#e377c2", "#17becf", "#bcbd22", "#7f7f7f", "#393b79", "#ad494a"]


# ════════════════════════════════════════════════════════════════
# Data storage
# ════════════════════════════════════════════════════════════════

class TraceBuffer:
    """Growable (t, v) arrays for one trace."""

    def __init__(self):
        self.t = np.empty(1024)
        self.v = np.empty(1024)
        self.n = 0

    def extend(self, t, v):
        t = np.atleast_1d(np.asarray(t, float))
        v = np.atleast_1d(np.asarray(v, float))
        need = self.n + len(t)
        if need > len(self.t):
            cap = max(need, 2 * len(self.t))
            self.t = np.concatenate([self.t[:self.n], np.empty(cap - self.n)])
            self.v = np.concatenate([self.v[:self.n], np.empty(cap - self.n)])
        self.t[self.n:need] = t
        self.v[self.n:need] = v
        self.n = need

    def data(self):
        return self.t[:self.n], self.v[:self.n]

    def recent_mean(self, span=0.25):
        if self.n == 0:
            return None
        t, v = self.data()
        i = np.searchsorted(t, t[-1] - span)
        return float(v[i:].mean())


def decimate(t, v, max_pts):
    """Min/max decimation: keeps peaks so fast NI data does not alias on screen."""
    n = len(t)
    if n <= max_pts:
        return t, v
    bins = max_pts // 2
    step = n // bins
    m = step * bins
    tb, vb = t[:m].reshape(bins, step), v[:m].reshape(bins, step)
    rows = np.arange(bins)
    i1, i2 = vb.argmin(1), vb.argmax(1)
    first, second = np.minimum(i1, i2), np.maximum(i1, i2)
    tt = np.empty(2 * bins)
    vv = np.empty(2 * bins)
    tt[0::2], tt[1::2] = tb[rows, first], tb[rows, second]
    vv[0::2], vv[1::2] = vb[rows, first], vb[rows, second]
    return np.concatenate([tt, t[m:]]), np.concatenate([vv, v[m:]])


# ════════════════════════════════════════════════════════════════
# Small widgets
# ════════════════════════════════════════════════════════════════

class ScrollFrame(ttk.Frame):
    """Vertically scrollable frame; put children in `.interior`."""

    def __init__(self, master, width=None, **kw):
        super().__init__(master, **kw)
        self.canvas = tk.Canvas(self, highlightthickness=0, background=PANEL, **({"width": width} if width else {}))
        bar = ttk.Scrollbar(self, orient="vertical", command=self.canvas.yview)
        self.interior = ttk.Frame(self.canvas)
        self._win = self.canvas.create_window((0, 0), window=self.interior, anchor="nw")
        self.canvas.configure(yscrollcommand=bar.set)
        self.canvas.pack(side="left", fill="both", expand=True)
        bar.pack(side="right", fill="y")
        self.interior.bind("<Configure>", lambda e: self.canvas.configure(scrollregion=self.canvas.bbox("all")))
        self.canvas.bind("<Configure>", lambda e: self.canvas.itemconfigure(self._win, width=e.width))
        self.bind("<Enter>", self._bind_wheel)
        self.bind("<Leave>", self._unbind_wheel)

    def _bind_wheel(self, _):
        self.bind_all("<MouseWheel>", self._wheel)
        self.bind_all("<Button-4>", lambda e: self.canvas.yview_scroll(-2, "units"))
        self.bind_all("<Button-5>", lambda e: self.canvas.yview_scroll(2, "units"))

    def _unbind_wheel(self, _):
        for seq in ("<MouseWheel>", "<Button-4>", "<Button-5>"):
            self.unbind_all(seq)

    def _wheel(self, e):
        self.canvas.yview_scroll(int(-e.delta / 120) or (-1 if e.delta > 0 else 1), "units")


def link_reciprocal(a, b, parse=float, fmt=lambda v: f"{v:.6g}"):
    """Keep two StringVars as reciprocals (period <-> frequency) while either is typed in."""
    busy = [False]

    def make(src, dst):
        def changed(*_):
            if busy[0]:
                return
            try:
                v = parse(src.get())
            except (ValueError, ZeroDivisionError):
                return
            if v > 0:
                busy[0] = True
                try:
                    dst.set(fmt(1.0 / v))
                finally:
                    busy[0] = False
        return changed

    a.trace_add("write", make(a, b))
    b.trace_add("write", make(b, a))


def fnum(var, name):
    try:
        return float(var.get())
    except ValueError:
        raise ValueError(f"{name}: '{var.get()}' is not a number")


# ════════════════════════════════════════════════════════════════
# Stimulus block (one per DAC / AO channel)
# ════════════════════════════════════════════════════════════════

class StimulusBlock(ttk.LabelFrame):
    def __init__(self, master, app, ch, saved=None):
        super().__init__(master, padding=(8, 4, 8, 6))
        self.app, self.ch = app, ch
        s = saved or {}
        self.mode = tk.StringVar(value=s.get("mode", "DC"))
        self.level = tk.StringVar(value=s.get("level", f"{ch.vmin:.3f}"))
        self.low = tk.StringVar(value=s.get("low", f"{ch.vmin:g}"))
        self.high = tk.StringVar(value=s.get("high", "1"))
        self.period = tk.StringVar(value=s.get("period", "4"))
        self.duty = tk.StringVar(value=s.get("duty", "50"))
        self.steps = tk.StringVar(value=s.get("steps", "0, 1, 2, 1"))
        self.dwell = tk.StringVar(value=s.get("dwell", "2"))
        self.repeat = tk.BooleanVar(value=s.get("repeat", True))
        self.show = tk.BooleanVar(value=s.get("show", True))
        self.alias = tk.StringVar(value=s.get("alias", ""))
        self.now_var = tk.StringVar(value="output: --")
        self.hint_var = tk.StringVar(value="")
        self._syncing = False
        self.removing = False
        ch.show = self.show.get()

        top = ttk.Frame(self)
        top.pack(fill="x")
        ttk.Label(top, text="Mode").pack(side="left")
        cb = ttk.Combobox(top, textvariable=self.mode, values=MODES, width=8, state="readonly")
        cb.pack(side="left", padx=(4, 8))
        cb.bind("<<ComboboxSelected>>", lambda e: self._show_mode())
        ttk.Label(top, text="Name").pack(side="left")
        ttk.Entry(top, textvariable=self.alias, width=9).pack(side="left", padx=(4, 6))
        ttk.Checkbutton(top, text="Plot", variable=self.show, command=self._show_changed).pack(side="left")
        ttk.Button(top, text="✕", width=3, style="Small.TButton", command=self._remove).pack(side="right")

        self.body = ttk.Frame(self)
        self.body.pack(fill="x", pady=(6, 0))

        # DC
        self.f_dc = ttk.Frame(self.body)
        ttk.Label(self.f_dc, text="Level (V)").grid(row=0, column=0, sticky="w")
        spin = ttk.Spinbox(self.f_dc, textvariable=self.level, from_=ch.vmin, to=ch.vmax,
                           increment=0.01, width=9, format="%.3f", command=self._apply)
        spin.grid(row=0, column=1, padx=6)
        self.level.set(s.get("level", f"{ch.vmin:.3f}"))
        spin.bind("<Return>", lambda e: self._apply())
        ttk.Button(self.f_dc, text="Set", width=6, style="Accent.TButton", command=self._apply).grid(row=0, column=2)
        self.scale = ttk.Scale(self.f_dc, from_=ch.vmin, to=ch.vmax, orient="horizontal", command=self._slider)
        self.scale.grid(row=1, column=0, columnspan=3, sticky="ew", pady=(6, 0))
        self.scale.bind("<ButtonRelease-1>", lambda e: self._apply())
        self.f_dc.columnconfigure(1, weight=1)

        # Sine / Square / Triangle / Ramp
        self.freq = tk.StringVar()
        link_reciprocal(self.period, self.freq)
        try:
            self.freq.set(f"{1 / float(self.period.get()):.6g}")
        except (ValueError, ZeroDivisionError):
            pass
        self.f_wave = ttk.Frame(self.body)
        for i, (label, var) in enumerate((("Low (V)", self.low), ("High (V)", self.high),
                                          ("Period (s)", self.period), ("Freq (Hz)", self.freq),
                                          ("Duty (%)", self.duty))):
            ttk.Label(self.f_wave, text=label).grid(row=0, column=i, sticky="w", padx=(0, 4))
            e = ttk.Entry(self.f_wave, textvariable=var, width=7)
            e.grid(row=1, column=i, sticky="w", padx=(0, 4))
            e.bind("<Return>", lambda ev: self._apply())
            if label.startswith("Duty"):
                self.duty_widgets = (self.f_wave.grid_slaves(row=0, column=i)[0], e)

        # Steps
        self.f_steps = ttk.Frame(self.body)
        ttk.Label(self.f_steps, text="Levels (V)").grid(row=0, column=0, sticky="w")
        e = ttk.Entry(self.f_steps, textvariable=self.steps, width=26)
        e.grid(row=0, column=1, columnspan=3, sticky="ew", padx=6)
        e.bind("<Return>", lambda ev: self._apply())
        ttk.Label(self.f_steps, text="Dwell (s)").grid(row=1, column=0, sticky="w", pady=(4, 0))
        ttk.Entry(self.f_steps, textvariable=self.dwell, width=8).grid(row=1, column=1, sticky="w", padx=6, pady=(4, 0))
        ttk.Checkbutton(self.f_steps, text="Repeat", variable=self.repeat).grid(row=1, column=2, sticky="w", pady=(4, 0))

        bottom = ttk.Frame(self)
        bottom.pack(fill="x", pady=(6, 0))
        self.apply_btn = ttk.Button(bottom, text="Apply", style="Accent.TButton", command=self._apply)
        ttk.Label(bottom, textvariable=self.now_var, style="Value.TLabel").pack(side="left")
        ttk.Label(self, textvariable=self.hint_var, style="Hint.TLabel", wraplength=340).pack(anchor="w")
        self._bottom = bottom
        self._sync_scale(self.level.get())
        self.update_title()
        self._show_mode()

    def update_title(self):
        ch = self.ch
        self.configure(text=f" {ch.key}  ·  {KIND_TEXT[ch.kind]}  ·  {ch.vmin:g} to {ch.vmax:g} V ")
        if ch.kind == "ni_dac" and ch.spec.mode != "DC":
            self.hint_var.set("NI DAQ path: every write is bit-banged SPI (see the NI write time in the "
                              "status bar), so the shape only updates a few times per second.")

    # ── UI helpers ──────────────────────────────────────────────
    def _show_mode(self):
        m = self.mode.get()
        for f in (self.f_dc, self.f_wave, self.f_steps):
            f.pack_forget()
        self.apply_btn.pack_forget()
        if m == "DC":
            self.f_dc.pack(fill="x")
        else:
            (self.f_steps if m == "Steps" else self.f_wave).pack(fill="x")
            self.apply_btn.pack(side="right")
            state = "normal" if m == "Square" else "disabled"
            for w in self.duty_widgets:
                w.configure(state=state)
        running = self.ch.spec.mode
        self.hint_var.set("" if m == running else f"Running: {self.ch.spec.describe()}. Press "
                          f"{'Set' if m == 'DC' else 'Apply'} to switch to {m}.")

    def _sync_scale(self, value):
        try:
            v = float(value)
        except ValueError:
            return
        self._syncing = True
        self.scale.set(min(max(v, self.ch.vmin), self.ch.vmax))
        self._syncing = False

    def _slider(self, value):
        if self._syncing:
            return
        v = round(float(value), 3)
        self.level.set(f"{v:.3f}")
        if self.mode.get() == "DC":
            self._apply(log=False)          # live while dragging; the worker coalesces

    def _show_changed(self):
        self.ch.show = self.show.get()

    def _remove(self):
        self.removing = True
        self.app.backend.remove_stimulus(self.ch.key)
        self.app.log(f"{self.ch.key}: removed (output set to {self.ch.vmin:g} V)")
        for child in self.winfo_children():
            try:
                child.configure(state="disabled")
            except tk.TclError:
                pass

    # ── apply ───────────────────────────────────────────────────
    def build_spec(self):
        m = self.mode.get()
        if m == "DC":
            spec = WaveSpec(mode="DC", level=fnum(self.level, "Level"))
        elif m == "Steps":
            spec = WaveSpec(mode="Steps", steps=parse_steps(self.steps.get()),
                            dwell=fnum(self.dwell, "Dwell"), repeat=self.repeat.get())
            if spec.dwell < 0.05:
                raise ValueError("Dwell must be at least 0.05 s")
        else:
            spec = WaveSpec(mode=m, low=fnum(self.low, "Low"), high=fnum(self.high, "High"),
                            period=fnum(self.period, "Period"), duty=fnum(self.duty, "Duty"))
            if spec.period < 0.1:
                raise ValueError("Period must be at least 0.1 s (software-timed output)")
            if not 0 <= spec.duty <= 100:
                raise ValueError("Duty must be 0-100 %")
        return spec

    def _apply(self, log=True):
        if self.removing:
            return
        try:
            spec = self.build_spec()
        except ValueError as exc:
            self.hint_var.set(f"⚠ {exc}")
            return
        lo, hi = spec.extent()
        clipped = lo < self.ch.vmin - 1e-9 or hi > self.ch.vmax + 1e-9
        self.app.backend.set_spec(self.ch.key, spec.restarted(time.perf_counter()))
        if spec.mode == "DC":
            self._sync_scale(spec.level)
        hints = []
        if clipped:
            hints.append(f"⚠ Output is limited to {self.ch.vmin:g} to {self.ch.vmax:g} V.")
        if spec.mode in ("Sine", "Square", "Triangle", "Ramp"):
            n = spec.period * self.app.update_hz()
            hints.append(f"≈ {n:.0f} updates per period at {self.app.update_hz():g} Hz."
                         + (" Too few: use a longer period." if n < 10 else ""))
        if spec.mode != "DC" and self.ch.kind == "ni_dac":
            hints.append("NI DAQ path: every write is bit-banged SPI (see the NI write time in the "
                         "status bar), so the shape only updates a few times per second.")
        self.hint_var.set(" ".join(hints))
        if log:
            self.app.log(f"{self.ch.key} → {spec.describe()}" + (" (clipped)" if clipped else ""))

    def refresh(self):
        ch = self.ch
        if ch.last_error:
            self.now_var.set(f"output: error ({ch.last_error})")
        elif ch.last_written is None:
            connected = self.app.backend.connected(KIND_DEVICE[ch.kind])
            self.now_var.set("output: waiting to write" if connected else "output: -- (not connected)")
        else:
            self.now_var.set(f"output: {ch.last_written:.4f} V")

    def state(self):
        return {k: (v.get()) for k, v in (
            ("mode", self.mode), ("level", self.level), ("low", self.low), ("high", self.high),
            ("period", self.period), ("duty", self.duty), ("steps", self.steps), ("dwell", self.dwell),
            ("repeat", self.repeat), ("show", self.show), ("alias", self.alias))}


# ════════════════════════════════════════════════════════════════
# Acquisition tab
# ════════════════════════════════════════════════════════════════

class AcqPanel(ttk.Frame):
    def __init__(self, master, app, saved):
        super().__init__(master)
        self.app = app
        self.vars = {}                     # key -> (on BooleanVar, alias StringVar, value StringVar)
        sel = set(saved.get("selected", []))
        aliases = saved.get("aliases", {})

        sf = ScrollFrame(self)
        sf.pack(fill="both", expand=True)
        root = sf.interior

        top = ttk.Frame(root, padding=(4, 4, 4, 8))
        top.grid(row=0, column=0, columnspan=3, sticky="ew")
        ttk.Label(top, text="ADS131A04 OSR", style="Field.TLabel").pack(side="left")
        self.osr = {}
        for chip in (1, 2):
            ttk.Label(top, text=f"  chip {chip}").pack(side="left")
            var = tk.StringVar(value=str(saved.get("osr", {}).get(str(chip), 4096)))
            cb = ttk.Combobox(top, textvariable=var, values=[str(o) for o in ADS_OSR_CHOICES],
                              width=6, state="readonly")
            cb.pack(side="left", padx=(4, 0))
            cb.bind("<<ComboboxSelected>>", lambda e, c=chip: self._osr_changed(c))
            self.osr[chip] = var
            app.backend.ads_osr[chip] = int(var.get())
        ttk.Button(top, text="Load ADS cal…", command=self._load_cal).pack(side="left", padx=(12, 4))
        ttk.Button(top, text="Clear cal", command=lambda: app.backend.call("STM32", "clear_cal")).pack(side="left")

        ttk.Label(top, text="     NI AI", style="Field.TLabel").pack(side="left")
        self.ni_mode = tk.StringVar(value=saved.get("ni_mode", "Polled"))
        cb = ttk.Combobox(top, textvariable=self.ni_mode, values=NI_MODES, width=14, state="readonly")
        cb.pack(side="left", padx=4)
        cb.bind("<<ComboboxSelected>>", lambda e: self._ni_changed())
        ttk.Label(top, text="rate (S/s/ch)").pack(side="left")
        self.ni_rate = tk.StringVar(value=str(saved.get("ni_rate", 1000)))
        e = ttk.Entry(top, textvariable=self.ni_rate, width=7)
        e.pack(side="left", padx=4)
        e.bind("<Return>", lambda ev: self._ni_changed())
        e.bind("<FocusOut>", lambda ev: self._ni_changed())

        groups = [
            ("ADS131A04 chip 1  (24-bit, differential)", ADS_KEYS[:4], 1, 0),
            ("ADS131A04 chip 2", ADS_KEYS[4:], 1, 1),
            ("STM32 ADC  (PA1-PA4, 0-3.3 V)", STM_ADC_KEYS, 1, 2),
            ("NI USB-6212 AI  ai0-ai3", NI_AI_KEYS[:4], 2, 0),
            ("NI USB-6212 AI  ai4-ai7", NI_AI_KEYS[4:], 2, 1),
        ]
        groups.append(("TIA current  (Amp B, ADS chip 2 CH4)", [TIA_KEY], 2, 2))
        frames = {}
        for title, keys, r, c in groups:
            lf = ttk.LabelFrame(root, text=f" {title} ", padding=(8, 2, 8, 6))
            lf.grid(row=r, column=c, sticky="nsew", padx=4, pady=4)
            frames[title] = lf
            ttk.Label(lf, text="Name (legend)", style="Hint.TLabel").grid(row=0, column=1, sticky="w")
            ttk.Label(lf, text="Value", style="Hint.TLabel").grid(row=0, column=2, sticky="w")
            for i, key in enumerate(keys, start=1):
                on = tk.BooleanVar(value=key in sel)
                alias = tk.StringVar(value=aliases.get(key, ""))
                val = tk.StringVar(value="--")
                text = "I_B" if key == TIA_KEY else key.split()[-1]
                ttk.Checkbutton(lf, text=text, variable=on, width=6,
                                command=self.update_selection).grid(row=i, column=0, sticky="w")
                ttk.Entry(lf, textvariable=alias, width=11).grid(row=i, column=1, sticky="w", padx=(0, 8))
                ttk.Label(lf, textvariable=val, width=12, style="Value.TLabel").grid(row=i, column=2, sticky="w")
                self.vars[key] = (on, alias, val)
        ttk.Label(frames["ADS131A04 chip 2"], style="Hint.TLabel",
                  text="CH3 = TIA Amp A out, CH4 = TIA Amp B out").grid(row=5, column=0, columnspan=3, sticky="w")
        tia = frames["TIA current  (Amp B, ADS chip 2 CH4)"]
        ttk.Label(tia, text="Range").grid(row=2, column=0, sticky="w", pady=(4, 0))
        self.tia_range = tk.StringVar(value=TIA_RANGE_TEXT.get(saved.get("tia_range", "B_20K")))
        cb = ttk.Combobox(tia, textvariable=self.tia_range, values=[TIA_RANGE_TEXT[r] for r in TIA_RANGES],
                          width=15, state="readonly")
        cb.grid(row=2, column=1, columnspan=2, sticky="w", pady=(4, 0))
        cb.bind("<<ComboboxSelected>>", lambda e: self._tia_range_changed())
        app.backend.tia_range = self._tia_label()
        ttk.Label(tia, style="Hint.TLabel", wraplength=250, justify="left", text=(
            "Uses hardware/tia.py with tia_cal.json. The range also sets chip 2 OSR "
            "(B_20K: 400, B_200K/B_2M: 4096). Treat readings below ~15 nA with caution.")).grid(
            row=3, column=0, columnspan=3, sticky="w", pady=(4, 0))
        note = ttk.Label(root, style="Hint.TLabel", wraplength=900, justify="left", text=(
            "ADS131A04, STM32 ADC, TIA and polled NI AI are read once per update (software-timed); "
            "hardware-timed NI AI runs at its own rate. Each STM32 USB call takes time: a DAC write was "
            "~18 ms on the bench, an ADS frame ~1-2 ms."))
        note.grid(row=3, column=0, columnspan=3, sticky="nw", padx=8, pady=(2, 8))
        self.update_selection()
        self._ni_changed(log=False)

    def update_selection(self):
        self.app.backend.selected = frozenset(k for k, (on, _, _) in self.vars.items() if on.get())

    def select(self, key, on=True, alias=None):
        """Tick / untick an acquisition channel (used by presets such as the RC ladder demo)."""
        var_on, var_alias, _ = self.vars[key]
        var_on.set(on)
        if alias is not None:
            var_alias.set(alias)
        self.update_selection()

    def _tia_label(self):
        return self.tia_range.get().split()[0]

    def _tia_range_changed(self):
        label = self._tia_label()
        self.app.backend.tia_range = label
        if self.app.backend.connected("STM32"):
            self.app.backend.call("STM32", "set_tia_range", label)
        self.app.log(f"TIA range {TIA_RANGE_TEXT[label]}")

    def set_osr_display(self, chip, osr):
        self.osr[chip].set(str(osr))

    def _osr_changed(self, chip):
        osr = int(self.osr[chip].get())
        self.app.backend.ads_osr[chip] = osr
        if self.app.backend.connected("STM32"):
            self.app.backend.call("STM32", "set_osr", chip, osr)

    def _ni_changed(self, log=True):
        b = self.app.backend
        try:
            rate = float(self.ni_rate.get())
            if not 1 <= rate <= 250_000:
                raise ValueError
        except ValueError:
            messagebox.showerror("NI AI rate", "Rate must be 1 to 250000 S/s per channel.")
            self.ni_rate.set(f"{b.ni_rate:g}")
            return
        b.ni_mode, b.ni_rate = self.ni_mode.get(), rate
        if log:
            self.app.log(f"NI AI: {b.ni_mode}" + (f" at {rate:g} S/s" if b.ni_mode != "Polled" else ""))

    def _load_cal(self):
        path = filedialog.askopenfilename(title="ADS131A04 calibration file", initialdir=bk.PROJECT_ROOT,
                                          filetypes=[("JSON", "*.json"), ("All files", "*.*")])
        if path:
            self.app.backend.ads_cal_file = path
            if self.app.backend.connected("STM32"):
                self.app.backend.call("STM32", "load_cal", path)
            else:
                self.app.log(f"ADS cal will be loaded on connect: {path}")

    def alias(self, key):
        return self.vars[key][1].get().strip() if key in self.vars else ""

    def refresh(self, store):
        for key, (on, _, val) in self.vars.items():
            buf = store.get(key)
            m = buf.recent_mean() if buf is not None else None
            val.set("--" if m is None else f"{m:+.4f} {unit_of(key)}")

    def state(self):
        return {"selected": sorted(self.app.backend.selected),
                "aliases": {k: a.get() for k, (_, a, _) in self.vars.items() if a.get().strip()},
                "osr": {str(c): int(v.get()) for c, v in self.osr.items()},
                "ni_mode": self.ni_mode.get(), "ni_rate": self.ni_rate.get(),
                "tia_range": self._tia_label()}


# ════════════════════════════════════════════════════════════════
# Digital I/O tab
# ════════════════════════════════════════════════════════════════

class DIOPanel(ttk.Frame):
    def __init__(self, master, app):
        super().__init__(master)
        self.app = app
        self.read_vars = {"STM32": {}, "NI": {}}
        self.out_vars = {"STM32": {}, "NI": {}}
        self.dir_vars = {"STM32": {}, "NI": {}}
        self.out_widgets = {"STM32": {}, "NI": {}}
        self.dir_widgets = {"STM32": {}, "NI": {}}
        self.auto = {"STM32": tk.BooleanVar(value=False), "NI": tk.BooleanVar(value=False)}
        try:
            from config import DIO_PORT
        except Exception:
            DIO_PORT = "port0"
        sf = ScrollFrame(self)
        sf.pack(fill="both", expand=True)
        inner = ttk.Frame(sf.interior, padding=6)
        inner.pack(fill="both", expand=True)
        ttk.Label(inner, style="Hint.TLabel", wraplength=900, justify="left", text=(
            "Board note: DIO from both controllers goes through SN74LVC8T245 level translators whose "
            "direction and level (1.8 / 3.3 / 5 V) are set by shunt jumpers, so the direction chosen "
            "here must match the jumper.")).pack(anchor="w", pady=(0, 6))
        stm = ttk.LabelFrame(inner, text=" STM32 digital I/O (PD pins) ", padding=8)
        stm.pack(side="left", fill="y", anchor="n", padx=(0, 8))
        ni = ttk.LabelFrame(inner, text=f" NI USB-6212 digital I/O ({DIO_PORT}) ", padding=8)
        ni.pack(side="left", fill="y", anchor="n")

        stm_pins = [(p, "OUT", False) for p in STM_DIO_FIXED_OUT] + \
                   [(p, "IN" if p in (8, 9) else "OUT", True) for p in STM_DIO_BIDIR]
        self._pin_table(stm, "STM32", [(p, f"PD{p}", d, sel) for p, d, sel in stm_pins], cols=2)
        self._pin_table(ni, "NI", [(x, f"line{x}", "IN", True) for x in NI_DIO_LINES], cols=1)
        for device, frame in (("STM32", stm), ("NI", ni)):
            row = ttk.Frame(frame)
            row.grid(row=99, column=0, columnspan=10, sticky="w", pady=(8, 0))
            ttk.Button(row, text="Read now", command=lambda d=device: app.backend.call(d, "dio_read")).pack(side="left")
            ttk.Checkbutton(row, text="Auto-read (1 Hz)", variable=self.auto[device],
                            command=lambda d=device: self._auto_changed(d)).pack(side="left", padx=8)
            ttk.Button(row, text="All outputs low", command=lambda d=device: self._all_low(d)).pack(side="left")
        ttk.Label(ni, style="Hint.TLabel", wraplength=300, justify="left", text=(
            "Lines start as inputs; an OUT line stays driven until set back to IN or NI disconnects. "
            "line1-3 show SPI when they carry the DAC80508 bus (controller = NI DAQ).")).grid(
            row=100, column=0, columnspan=10, sticky="w", pady=(6, 0))
        for p, d, _ in stm_pins:
            app.backend.stm_dio_out[p] = d

    def _pin_table(self, frame, device, pins, cols):
        per_col = (len(pins) + cols - 1) // cols
        for idx, (pin, label, direction, selectable) in enumerate(pins):
            c0 = (idx // per_col) * 5
            r = idx % per_col + 1
            if r == 1:
                for j, h in enumerate(("Pin", "Dir", "Output", "Read")):
                    ttk.Label(frame, text=h, style="Hint.TLabel").grid(row=0, column=c0 + j, sticky="w", padx=(0, 6))
            ttk.Label(frame, text=label, width=6).grid(row=r, column=c0, sticky="w")
            dvar = tk.StringVar(value=direction)
            if selectable:
                cb = ttk.Combobox(frame, textvariable=dvar, values=("OUT", "IN"), width=5, state="readonly")
                cb.grid(row=r, column=c0 + 1, sticky="w", padx=(0, 6))
                cb.bind("<<ComboboxSelected>>", lambda e, d=device, p=pin: self._dir_changed(d, p))
                self.dir_widgets[device][pin] = cb
            else:
                ttk.Label(frame, text="OUT", width=6).grid(row=r, column=c0 + 1, sticky="w")
            ovar = tk.BooleanVar(value=False)
            chk = ttk.Checkbutton(frame, text="High", variable=ovar,
                                  command=lambda d=device, p=pin: self._write(d, p))
            chk.grid(row=r, column=c0 + 2, sticky="w", padx=(0, 6))
            if direction == "IN":
                chk.configure(state="disabled")
            rvar = tk.StringVar(value="?")
            tk.Label(frame, textvariable=rvar, width=3, background=PANEL, foreground=MUTED,
                     font=(FONT, 9, "bold")).grid(row=r, column=c0 + 3, sticky="w", padx=(0, 14))
            self.dir_vars[device][pin], self.out_vars[device][pin] = dvar, ovar
            self.read_vars[device][pin], self.out_widgets[device][pin] = rvar, chk

    def lock_ni_dac_lines(self, lines, locked):
        for pin in lines:
            if pin not in self.dir_vars["NI"]:
                continue
            self.dir_vars["NI"][pin].set("SPI" if locked else "IN")
            self.dir_widgets["NI"][pin].configure(state="disabled" if locked else "readonly")
            self.out_widgets["NI"][pin].configure(state="disabled")
            self.out_vars["NI"][pin].set(False)
            self.read_vars["NI"][pin].set("-" if locked else "?")

    def _dir_changed(self, device, pin):
        d = self.dir_vars[device][pin].get()
        self.out_widgets[device][pin].configure(state="normal" if d == "OUT" else "disabled")
        if device == "STM32":
            self.app.backend.stm_dio_out[pin] = d
            self.app.backend.call(device, "dio_direction", pin, d)
        else:
            self.app.backend.call(device, "dio_direction", pin, d, self.out_vars[device][pin].get())

    def _write(self, device, pin):
        self.app.backend.call(device, "dio_write", pin, int(self.out_vars[device][pin].get()))

    def _all_low(self, device):
        for pin, var in self.out_vars[device].items():
            var.set(False)
        self.app.backend.call(device, "dio_all_low")

    def _auto_changed(self, device):
        self.app.backend.dio_autoread[device] = self.auto[device].get()

    def update_states(self, device, states):
        for pin, v in states.items():
            var = self.read_vars[device].get(pin)
            if var is not None:
                var.set(str(int(v)))


# ════════════════════════════════════════════════════════════════
# Main window
# ════════════════════════════════════════════════════════════════

class StationApp:
    def __init__(self, root, settings_file=SETTINGS_FILE, title="Test Station Control"):
        self.root = root
        self.settings_file = settings_file
        self.title = title
        saved = self._load_settings()
        self.backend = StationBackend(stm_dio_out=STM_DIO_FIXED_OUT, ni_dio_lines=NI_DIO_LINES)
        self.backend.update_period = 1.0 / float(saved.get("update_hz", DEFAULT_UPDATE_HZ))
        if saved.get("dac_controller") in DAC_CONTROLLERS:
            self.backend.dac_controller = saved["dac_controller"]
        self.backend.dac_ext_ref = bool(saved.get("dac_ext_ref", False))
        self.overlays = {}             # extra computed traces (e.g. a model), key -> (label, axis, color_key)
        self.external = {}             # instrument traces (DMM, scope measurements), key -> (label, axis)
        self.instruments = None        # InstrumentsWindow, created on first use
        self.bode = None               # BodeWindow, created on first use
        self.saved_bode = saved.get("bode", {})
        self.store = {}
        self.blocks = {}
        self.colors = {}
        self.lines = {}
        self.legend_keys = None
        self.dev_status = {"STM32": "disconnected", "NI": "disconnected"}
        self.dev_stats = {"STM32": "", "NI": ""}

        root.title(title)
        root.geometry("1440x900")
        root.minsize(1150, 720)
        self._style()
        self._build(saved)
        self.backend.capture_console()
        for item in saved.get("stimuli", []):
            kind = "dac" if item["kind"] in ("dac", "stm_dac", "ni_dac") else item["kind"]
            self._add_block(kind, item["a"], item.get("b"), item.get("fields"), quiet_log=True)
        self._update_ctrl_hint()
        self.dio.lock_ni_dac_lines(self.backend.ni_dac_lines(), self.backend.dac_controller == "NI DAQ")
        root.protocol("WM_DELETE_WINDOW", self.on_close)
        root.after(50, self._pump)
        root.after(PLOT_REFRESH_MS, self._refresh)
        self.log("Ready.")

    # ── look ────────────────────────────────────────────────────
    def _style(self):
        self.root.configure(background=BG)
        st = ttk.Style(self.root)
        try:
            st.theme_use("clam")
        except tk.TclError:
            pass
        st.configure(".", font=(FONT, 9))
        st.configure("TFrame", background=PANEL)
        st.configure("App.TFrame", background=BG)
        st.configure("TLabel", background=PANEL, foreground=TEXT, font=(FONT, 9))
        st.configure("App.TLabel", background=BG, foreground=TEXT)
        st.configure("Title.TLabel", background=BG, font=(FONT, 15, "bold"), foreground="#192735")
        st.configure("Subtitle.TLabel", background=BG, font=(FONT, 9), foreground=MUTED)
        st.configure("Field.TLabel", font=(FONT, 9, "bold"), foreground="#334555")
        st.configure("Hint.TLabel", font=(FONT, 8), foreground="#778795")
        st.configure("Value.TLabel", font=("Consolas", 9), foreground="#1e5b49")
        st.configure("Status.TLabel", background=BG, font=(FONT, 9), foreground=MUTED)
        st.configure("TLabelframe", background=PANEL, bordercolor="#d9e1e8")
        st.configure("TLabelframe.Label", background=PANEL, foreground="#334555", font=(FONT, 9, "bold"))
        st.configure("TCheckbutton", background=PANEL)
        st.configure("App.TCheckbutton", background=BG)
        st.configure("TButton", padding=(9, 4))
        st.configure("Small.TButton", padding=(2, 1))
        st.configure("Accent.TButton", background=ACCENT, foreground="#ffffff", font=(FONT, 9, "bold"))
        st.map("Accent.TButton", background=[("active", "#20694f"), ("disabled", "#aabcb5")])
        st.configure("Danger.TButton", background=DANGER, foreground="#ffffff", font=(FONT, 9, "bold"))
        st.map("Danger.TButton", background=[("active", "#963a2f")])
        st.configure("TNotebook", background=BG, borderwidth=0)
        st.configure("TNotebook.Tab", padding=(12, 5), background="#e2e8ed")
        st.map("TNotebook.Tab", background=[("selected", PANEL)], foreground=[("selected", "#1e5b49")])
        st.configure("TPanedwindow", background=BG)

    def _build(self, saved):
        root = self.root
        # header: title + connections
        head = ttk.Frame(root, style="App.TFrame", padding=(14, 10, 14, 4))
        head.pack(fill="x")
        titles = ttk.Frame(head, style="App.TFrame")
        titles.pack(side="left")
        ttk.Label(titles, text=self.title, style="Title.TLabel").pack(anchor="w")
        ttk.Label(titles, style="Subtitle.TLabel",
                  text="DAC80508 x5 · ADS131A04 x2 · STM32 ADC/DIO · NI USB-6212").pack(anchor="w")

        conn = ttk.Frame(head, style="App.TFrame")
        conn.pack(side="right")
        try:
            from config import STM_COM_PORT, DEVICE
        except Exception:
            STM_COM_PORT, DEVICE = "COM4", "Dev1"
        self.port_var = tk.StringVar(value=saved.get("port", STM_COM_PORT))
        self.dev_var = tk.StringVar(value=saved.get("ni_device", DEVICE))
        self.zero_on_connect = tk.BooleanVar(value=saved.get("zero_on_connect", True))
        ttk.Label(conn, text="STM32 port", style="App.TLabel").grid(row=0, column=0, padx=(0, 4))
        self.port_cb = ttk.Combobox(conn, textvariable=self.port_var, width=9, postcommand=self._list_ports)
        self.port_cb.grid(row=0, column=1)
        self.stm_btn = ttk.Button(conn, text="Connect", width=11, command=lambda: self._toggle("STM32"))
        self.stm_btn.grid(row=0, column=2, padx=4)
        self.stm_dot = tk.Label(conn, text="●", fg="#9aa7b2", bg=BG, font=(FONT, 12))
        self.stm_dot.grid(row=0, column=3)
        ttk.Checkbutton(conn, text="DACs to 0 V on connect", variable=self.zero_on_connect,
                        style="App.TCheckbutton").grid(row=1, column=0, columnspan=4, sticky="w")
        ttk.Label(conn, text="NI device", style="App.TLabel").grid(row=0, column=4, padx=(18, 4))
        ttk.Entry(conn, textvariable=self.dev_var, width=7).grid(row=0, column=5)
        self.ni_btn = ttk.Button(conn, text="Connect", width=11, command=lambda: self._toggle("NI"))
        self.ni_btn.grid(row=0, column=6, padx=4)
        self.ni_dot = tk.Label(conn, text="●", fg="#9aa7b2", bg=BG, font=(FONT, 12))
        self.ni_dot.grid(row=0, column=7)

        # toolbar: run / save
        bar = ttk.Frame(root, style="App.TFrame", padding=(14, 2, 14, 8))
        bar.pack(fill="x")
        self.start_btn = ttk.Button(bar, text="▶  Start", style="Accent.TButton", command=self.start)
        self.start_btn.pack(side="left")
        self.stop_btn = ttk.Button(bar, text="■  Stop", command=self.stop, state="disabled")
        self.stop_btn.pack(side="left", padx=4)
        ttk.Button(bar, text="Clear", command=self.clear).pack(side="left")
        ttk.Label(bar, text="Update rate (Hz)", style="App.TLabel").pack(side="left", padx=(18, 4))
        self.rate_var = tk.StringVar(value=f"{1 / self.backend.update_period:g}")
        sp = ttk.Spinbox(bar, textvariable=self.rate_var, values=(1, 2, 5, 10, 20, 30, 50), width=5,
                         command=self._rate_changed)
        sp.pack(side="left")
        self.rate_var.set(f"{1 / self.backend.update_period:g}")
        sp.bind("<Return>", lambda e: self._rate_changed())
        sp.bind("<FocusOut>", lambda e: self._rate_changed())
        ttk.Button(bar, text="External instruments…", command=self.open_instruments).pack(side="left", padx=(18, 6))
        ttk.Button(bar, text="Amplifier Bode…", command=self.open_bode).pack(side="left", padx=(0, 6))
        self.ext_var = tk.StringVar(value="External: not scanned")
        ttk.Label(bar, textvariable=self.ext_var, style="Status.TLabel").pack(side="left")
        ttk.Button(bar, text="All outputs 0 V", style="Danger.TButton",
                   command=self.zero_outputs).pack(side="right")
        ttk.Button(bar, text="Save data…", command=self.save_data).pack(side="right", padx=(0, 12))
        ttk.Button(bar, text="Save plot…", command=self.save_plot).pack(side="right", padx=4)

        # main area
        main = ttk.PanedWindow(root, orient="horizontal")
        main.pack(fill="both", expand=True, padx=14)
        left = ttk.Frame(main, style="App.TFrame")
        right = ttk.PanedWindow(main, orient="vertical")
        main.add(left, weight=0)
        main.add(right, weight=1)

        # stimulus column
        stim = ttk.LabelFrame(left, text=" Stimulus ", padding=(8, 4, 4, 4))
        stim.pack(fill="both", expand=True, padx=(0, 8))
        ctrl = ttk.Frame(stim)
        ctrl.pack(fill="x", pady=(0, 4))
        ttk.Label(ctrl, text="DAC80508 controller", style="Field.TLabel").pack(side="left")
        self.dac_ctrl = tk.StringVar(value=self.backend.dac_controller)
        cb = ttk.Combobox(ctrl, textvariable=self.dac_ctrl, values=DAC_CONTROLLERS, width=8, state="readonly")
        cb.pack(side="left", padx=(6, 8))
        cb.bind("<<ComboboxSelected>>", lambda e: self._controller_changed())
        self.ref_lbl = ttk.Label(ctrl, text="ref")
        self.ni_ref = tk.StringVar(value=NI_REF_CHOICES[1 if self.backend.dac_ext_ref else 0])
        self.ref_cb = ttk.Combobox(ctrl, textvariable=self.ni_ref, values=NI_REF_CHOICES, width=15, state="readonly")
        self.ref_cb.bind("<<ComboboxSelected>>", lambda e: self._ref_changed())
        self.ctrl_hint = tk.StringVar()
        ttk.Label(stim, textvariable=self.ctrl_hint, style="Hint.TLabel", wraplength=390,
                  justify="left").pack(fill="x", pady=(0, 6))
        add = ttk.Frame(stim)
        add.pack(fill="x", pady=(0, 6))
        self.add_src = tk.StringVar(value="DAC80508")
        self.add_chip = tk.StringVar(value="1")
        self.add_ch = tk.StringVar(value="1")
        src = ttk.Combobox(add, textvariable=self.add_src, values=("DAC80508", "NI AO"), width=10, state="readonly")
        src.pack(side="left")
        src.bind("<<ComboboxSelected>>", lambda e: self._src_changed())
        self.chip_lbl = ttk.Label(add, text="Chip")
        self.chip_lbl.pack(side="left", padx=(8, 2))
        self.chip_sp = ttk.Spinbox(add, textvariable=self.add_chip, from_=1, to=5, width=3, state="readonly")
        self.chip_sp.pack(side="left")
        self.ch_lbl = ttk.Label(add, text="Ch")
        self.ch_lbl.pack(side="left", padx=(8, 2))
        self.ch_sp = ttk.Spinbox(add, textvariable=self.add_ch, from_=1, to=8, width=3, state="readonly")
        self.ch_sp.pack(side="left")
        ttk.Button(add, text="Add", style="Accent.TButton", width=6, command=self._add_clicked).pack(side="left", padx=8)
        self.stim_scroll = ScrollFrame(stim, width=410)
        self.stim_scroll.pack(fill="both", expand=True)
        self.empty_hint = ttk.Label(self.stim_scroll.interior, style="Hint.TLabel", wraplength=340, justify="left",
                                    text="Pick a DAC (chip 1-5, channel 1-8) or an NI AO channel and press Add. "
                                         "Its control block appears here. ✕ on a block sets that output "
                                         "to 0 V and removes the block.")
        self.empty_hint.pack(anchor="w", pady=6)

        # plot
        plot_panel = ttk.Frame(right, padding=(6, 4, 6, 0))
        right.add(plot_panel, weight=3)
        opts = ttk.Frame(plot_panel)
        opts.pack(fill="x")
        self.window_var = tk.StringVar(value=str(saved.get("window_s", 30)))
        self.show_all = tk.BooleanVar(value=False)
        self.auto_y = tk.BooleanVar(value=True)
        self.ymin_var, self.ymax_var = tk.StringVar(value="0"), tk.StringVar(value="5")
        self.split_var = tk.BooleanVar(value=saved.get("split", False))
        self.freeze = tk.BooleanVar(value=False)
        ttk.Label(opts, text="Window (s)").pack(side="left")
        ttk.Entry(opts, textvariable=self.window_var, width=6).pack(side="left", padx=4)
        ttk.Checkbutton(opts, text="Show all", variable=self.show_all).pack(side="left", padx=(0, 12))
        ttk.Checkbutton(opts, text="Auto Y", variable=self.auto_y).pack(side="left")
        ttk.Label(opts, text="Y min").pack(side="left", padx=(8, 2))
        ttk.Entry(opts, textvariable=self.ymin_var, width=6).pack(side="left")
        ttk.Label(opts, text="Y max").pack(side="left", padx=(8, 2))
        ttk.Entry(opts, textvariable=self.ymax_var, width=6).pack(side="left")
        ttk.Checkbutton(opts, text="Stimulus on its own axis", variable=self.split_var,
                        command=self._build_axes).pack(side="left", padx=(14, 0))
        ttk.Checkbutton(opts, text="Freeze view (zoom/pan)", variable=self.freeze).pack(side="left", padx=(14, 0))
        self.fig = Figure(figsize=(9, 4.6), dpi=100)
        self.canvas = FigureCanvasTkAgg(self.fig, master=plot_panel)
        tb = NavigationToolbar2Tk(self.canvas, plot_panel, pack_toolbar=False)
        tb.update()
        tb.pack(side="bottom", fill="x")
        self.canvas.get_tk_widget().pack(fill="both", expand=True)
        self.canvas.get_tk_widget().bind("<Configure>", lambda e: self._layout(), add="+")
        self._build_axes()

        # tabs
        nb = self.notebook = ttk.Notebook(right)
        right.add(nb, weight=2)
        self.acq = AcqPanel(nb, self, saved.get("acq", {}))
        self.dio = DIOPanel(nb, self)
        logf = ttk.Frame(nb)
        self.log_text = tk.Text(logf, wrap="word", state="disabled", background="#101820", foreground="#d5e1e9",
                                font=("Consolas", 9), relief="flat", padx=10, pady=6, height=8)
        sb = ttk.Scrollbar(logf, orient="vertical", command=self.log_text.yview)
        self.log_text.configure(yscrollcommand=sb.set)
        self.log_text.pack(side="left", fill="both", expand=True)
        sb.pack(side="right", fill="y")
        self.log_text.tag_configure("error", foreground="#ff9c8f")
        self.log_text.tag_configure("gui", foreground="#8fd9b7")
        nb.add(self.acq, text="Acquisition")
        nb.add(self.dio, text="Digital I/O")
        nb.add(logf, text="Log")

        # status bar
        status = ttk.Frame(root, style="App.TFrame", padding=(14, 4))
        status.pack(fill="x")
        self.status_var = tk.StringVar()
        self.status_lbl = ttk.Label(status, textvariable=self.status_var, style="Status.TLabel")
        self.status_lbl.pack(side="left")
        self.acq_var = tk.StringVar(value="Stopped")
        ttk.Label(status, textvariable=self.acq_var, style="Status.TLabel").pack(side="right")

    # ── logging ─────────────────────────────────────────────────
    def log(self, text, tag="gui"):
        self.backend.log(text, tag)

    def _log_line(self, text, tag):
        stamp = datetime.now().strftime("%H:%M:%S")
        self.log_text.configure(state="normal")
        self.log_text.insert("end", f"{stamp}  {text}\n", tag if tag in ("error", "gui") else ())
        lines = int(self.log_text.index("end-1c").split(".")[0])
        if lines > 3000:
            self.log_text.delete("1.0", f"{lines - 3000}.0")
        self.log_text.see("end")
        self.log_text.configure(state="disabled")

    # ── connections ─────────────────────────────────────────────
    def _list_ports(self):
        ports = []
        try:
            from serial.tools import list_ports
            ports = [p.device for p in list_ports.comports()]
        except Exception:
            pass
        self.port_cb.configure(values=ports)

    def _toggle(self, device):
        b = self.backend
        btn = self.stm_btn if device == "STM32" else self.ni_btn
        if b.connected(device):
            b.disconnect(device)
            btn.configure(text="Disconnecting…", state="disabled")
            return
        btn.configure(text="Connecting…", state="disabled")
        if device == "STM32":
            self.log(f"Connecting STM32 on {self.port_var.get()}…")
            b.connect_stm(self.port_var.get().strip(), self.zero_on_connect.get())
        else:
            self.log(f"Connecting NI {self.dev_var.get()}…")
            b.connect_ni(self.dev_var.get().strip())

    def _on_connected(self, device, ok, info):
        btn, dot = (self.stm_btn, self.stm_dot) if device == "STM32" else (self.ni_btn, self.ni_dot)
        btn.configure(text="Disconnect" if ok else "Connect", state="normal")
        dot.configure(fg="#2e9b6f" if ok else ("#9aa7b2" if info == "disconnected" else DANGER))
        self.dev_status[device] = info if ok else ("disconnected" if info == "disconnected" else "connect failed")
        self.dev_stats[device] = ""
        if ok or info == "disconnected":        # failures were already logged by the worker
            self.log(f"{device}: {'connected (' + info + ')' if ok else info}")
        if ok and device == "STM32" and self.zero_on_connect.get():
            self.log("STM32: all DAC80508 outputs set to 0 V (DAC_CLEAR); blocks are rewritten next update.")

    def _on_stats(self, device, s):
        parts = [f"{s['rate_hz']:.1f}/{s['target_hz']:g} Hz"]
        names = {"loop": "loop", "write": "write", "ads": "ADS frame", "tia": "TIA", "stmadc": "STM ADC",
                 "ai": "AI read"}
        for k, label in names.items():
            if k + "_ms" in s:
                parts.append(f"{label} {s[k + '_ms']:.1f} ms")
        slow = s["rate_hz"] < 0.9 * s["target_hz"] and s.get("loop_ms", 0) > 0.9e3 / s["target_hz"]
        self.dev_stats[device] = " · ".join(parts) + ("  ⚠ slower than update rate" if slow else "")

    # ── stimulus ────────────────────────────────────────────────
    def _src_changed(self):
        if self.add_src.get() == "NI AO":
            self.chip_sp.configure(state="disabled")
            self.ch_sp.configure(from_=0, to=1)
            self.add_ch.set("0")
        else:
            self.chip_sp.configure(state="readonly")
            self.ch_sp.configure(from_=1, to=8)
            self.add_ch.set("1")

    def _update_ctrl_hint(self):
        if self.backend.dac_controller == "NI DAQ":
            self.ref_lbl.pack(side="left")
            self.ref_cb.pack(side="left", padx=(4, 0))
            self.ctrl_hint.set("Board jumper on NI: the chain is bit-banged from NI port0 line1-3 "
                               "(software-timed, slow). Reference must match the board: External only "
                               "if the ADR4525 0 Ω is fitted (both on = contention).")
        else:
            self.ref_lbl.pack_forget()
            self.ref_cb.pack_forget()
            self.ctrl_hint.set("Board jumper on STM: the chain is driven by the STM32 "
                               "(PE11 SDI, PE12 SCLK, PE14 CS) over USB.")

    def _controller_changed(self):
        new, old = self.dac_ctrl.get(), self.backend.dac_controller
        if new == old:
            return
        dac_blocks = [b for b in self.blocks.values() if b.ch.kind in ("stm_dac", "ni_dac") and not b.removing]
        jumper = "NI" if new == "NI DAQ" else "STM"
        if dac_blocks and not messagebox.askokcancel(
                "DAC80508 controller",
                f"One shunt jumper selects the controller for the whole DAC chain.\n\n"
                f"Move the jumper to {jumper}, then press OK. All {len(dac_blocks)} DAC blocks "
                f"switch to {new} and their current settings are rewritten through it."):
            self.dac_ctrl.set(old)
            return
        self.backend.set_dac_controller(new)
        for blk in dac_blocks:
            blk.update_title()
        self._update_ctrl_hint()
        self.dio.lock_ni_dac_lines(self.backend.ni_dac_lines(), new == "NI DAQ")
        self.log(f"DAC80508 controller → {new} (board jumper on {jumper})")

    def _ref_changed(self):
        self.backend.dac_ext_ref = self.ni_ref.get() == NI_REF_CHOICES[1]
        self.log(f"NI-path DAC80508 reference: {self.ni_ref.get()} (applied at the next NI DAC init)")
        if self.backend.connected("NI"):
            self.backend.call("NI", "dac_reinit")

    def _add_clicked(self):
        if self.add_src.get() == "NI AO":
            self._add_block("ni_ao", int(self.add_ch.get()), None)
        else:
            self._add_block("dac", int(self.add_chip.get()), int(self.add_ch.get()))

    def add_stimulus_block(self, kind, a, b=None, fields=None):
        """Public helper for presets: kind 'dac' (current controller) or 'ni_ao'.
        Returns the block (existing or new)."""
        key = bk.ao_key(a) if kind == "ni_ao" else bk.dac_key(a, b)
        if key not in self.blocks:
            self._add_block(kind, a, b, fields, quiet_log=True)
        return self.blocks.get(key)

    def set_overlay(self, key, label, t, v, axis="meas", color_key=None):
        """Show a computed trace (dotted), e.g. a circuit model. Replaces earlier data."""
        self.overlays[key] = (label, axis, color_key)
        buf = TraceBuffer()
        buf.extend(t, v)
        self.store[key] = buf

    def remove_overlay(self, key):
        self.overlays.pop(key, None)
        self.store.pop(key, None)

    def _add_block(self, kind, a, b, fields=None, quiet_log=False):
        ch = self.backend.add_stimulus(kind, a, b)
        if ch is None:
            key = bk.ao_key(a) if kind == "ni_ao" else bk.dac_key(a, b)
            if not quiet_log:
                messagebox.showinfo("Stimulus", f"{key} already has a control block.")
            return
        self.empty_hint.pack_forget()
        block = StimulusBlock(self.stim_scroll.interior, self, ch, fields)
        block.pack(fill="x", pady=(0, 8), padx=(0, 6))
        self.blocks[ch.key] = block
        if not quiet_log:
            self.log(f"{ch.key}: control block added (starts at DC {ch.vmin:g} V; press Set to change)")

    # ── external instruments ────────────────────────────────────
    def open_instruments(self):
        if self.instruments is None:
            import instruments_gui
            self.instruments = instruments_gui.InstrumentsWindow(self)
            self.instruments.scan()               # auto-detect + connect on first open
        self.instruments.show()

    def open_bode(self):
        if self.bode is None:
            import bode_gui
            self.bode = bode_gui.BodeWindow(self)
        self.bode.show()

    def register_external(self, key, label, unit):
        self.external[key] = (label, "cur" if unit == "µA" else "meas")
        EXTRA_UNITS[key] = unit

    def unregister_external(self, key):
        self.external.pop(key, None)

    def update_hz(self):
        return 1.0 / self.backend.update_period

    def _rate_changed(self):
        try:
            hz = float(self.rate_var.get())
            if not 0.5 <= hz <= 100:
                raise ValueError
        except ValueError:
            self.rate_var.set(f"{self.update_hz():g}")
            return
        if abs(hz - self.update_hz()) > 1e-9:
            self.backend.update_period = 1.0 / hz
            self.log(f"Update rate {hz:g} Hz")

    def zero_outputs(self):
        self.backend.zero_all_outputs()
        if self.instruments is not None:
            self.instruments.all_afg_off()
        for blk in self.blocks.values():
            blk.mode.set("DC")
            blk.level.set(f"{blk.ch.vmin:.3f}")
            blk._sync_scale(blk.ch.vmin)
            blk._show_mode()
        self.log("All outputs → 0 V (DAC_CLEAR / NI AO zero); waveforms stopped.")

    # ── acquisition ─────────────────────────────────────────────
    def start(self):
        if self.bode is not None and self.bode.running():
            messagebox.showinfo("Start", "The Bode window is measuring with the NI DAQ. Stop it first.")
            return
        empty = not any(buf.n for buf in self.store.values())
        self.backend.start(reset_clock=empty)
        self.start_btn.configure(state="disabled")
        self.stop_btn.configure(state="normal")
        if not self.backend.selected:
            self.log("Started. No acquisition channels are ticked (Acquisition tab); only stimulus is plotted.")
        else:
            self.log("Started: " + ", ".join(sorted(self.backend.selected)))

    def stop(self):
        self.backend.stop()
        self.start_btn.configure(state="normal")
        self.stop_btn.configure(state="disabled")
        self.log("Stopped.")

    def clear(self):
        self.backend.reset_clock()
        self.store.clear()
        for line in self.lines.values():
            line.remove()
        self.lines.clear()
        self.legend_keys = None
        self._layout()

    def _buf(self, key):
        buf = self.store.get(key)
        if buf is None:
            buf = self.store[key] = TraceBuffer()
        return buf

    def _pump(self):
        pts = {}
        epoch = self.backend.epoch
        try:
            for _ in range(20000):
                ev = self.backend.events.get_nowait()
                kind = ev[0]
                if kind == "pt":
                    if ev[4] == epoch:
                        t, v = pts.setdefault(ev[1], ([], []))
                        t.append(ev[2])
                        v.append(ev[3])
                elif kind == "block":
                    if ev[4] == epoch:
                        self._buf(ev[1]).extend(ev[2], ev[3])
                elif kind == "log":
                    self._log_line(ev[1], ev[2])
                elif kind == "connected":
                    self._on_connected(*ev[1:])
                elif kind == "stats":
                    self._on_stats(*ev[1:])
                elif kind == "dio":
                    self.dio.update_states(ev[1], ev[2])
                elif kind == "osr":
                    self.acq.set_osr_display(ev[1], ev[2])
                elif kind == "deselect":
                    self.acq.select(ev[1], False)
        except queue.Empty:
            pass
        for key, (t, v) in pts.items():
            self._buf(key).extend(t, v)
        self.root.after(50, self._pump)

    # ── plot ────────────────────────────────────────────────────
    def _build_axes(self):
        self.fig.clf()
        self.lines.clear()
        self.legend_keys = None
        if self.split_var.get():
            self.ax_stim = self.fig.add_subplot(2, 1, 1)
            self.ax_meas = self.fig.add_subplot(2, 1, 2, sharex=self.ax_stim)
            self.ax_stim.set_ylabel("Stimulus (V)")
            self.ax_meas.set_ylabel("Measured (V)")
            self.ax_stim.tick_params(labelbottom=False)
        else:
            self.ax_stim = self.ax_meas = self.fig.add_subplot(1, 1, 1)
            self.ax_meas.set_ylabel("Voltage (V)")
        self.ax_meas.set_xlabel("Time (s)")
        for ax in {self.ax_stim, self.ax_meas}:
            ax.grid(True, alpha=0.3)
            ax.tick_params(labelsize=8)
        self.ax_cur = self.ax_meas.twinx()
        self.ax_cur.set_ylabel("Current (µA)")
        self.ax_cur.tick_params(labelsize=8)
        self.ax_cur.set_visible(False)
        self._layout()

    def _layout(self):
        """Margins in pixels (so labels never clip), legend in a band above the axes."""
        widget = self.canvas.get_tk_widget()
        w, h = max(widget.winfo_width(), 300), max(widget.winfo_height(), 200)
        n = len(self.lines)
        ncol = max(1, min(n, int((w - 70) // 190))) if n else 1
        rows = -(-n // ncol) if n else 0
        top_px = 10 + 17 * rows
        left = 64 / w
        right_px = 64 if self.ax_cur.get_visible() else 14
        self.fig.subplots_adjust(left=left, right=1 - right_px / w, bottom=46 / h,
                                 top=1 - top_px / h, hspace=0.06)
        for lg in list(self.fig.legends):
            lg.remove()
        if n:
            self.fig.legend(handles=list(self.lines.values()), loc="upper left", ncol=ncol,
                            bbox_to_anchor=(left - 0.01, 1 - 2 / h), fontsize=8, frameon=False,
                            handlelength=2.4, columnspacing=1.4, borderaxespad=0.0)
        self.canvas.draw_idle()

    def _visible(self):
        """key -> (label, axis 'stim'|'meas'|'cur', style 'set'|'meas'|'model', color key)"""
        out = {}
        for key, blk in self.blocks.items():
            if blk.show.get() and not blk.removing:
                alias = blk.alias.get().strip()
                k = key + SET_SUFFIX
                out[k] = (f"{alias} ({key} set)" if alias else f"{key} set", "stim", "set", k)
        for key in sorted(self.backend.selected):
            alias = self.acq.alias(key)
            label = f"{alias} ({key})" if alias else key
            if key == TIA_KEY:
                label += " [µA]"
            out[key] = (label, "cur" if key == TIA_KEY else "meas", "meas", key)
        for key, (label, axis, color_key) in self.overlays.items():
            if key in self.store:
                out[key] = (label, axis, "model", color_key or key)
        for key, (label, axis) in self.external.items():
            out[key] = (label + (" [µA]" if axis == "cur" else ""), axis, "meas", key)
        return out

    def _color(self, key):
        if key not in self.colors:
            self.colors[key] = TRACE_COLORS[len(self.colors) % len(TRACE_COLORS)]
        return self.colors[key]

    def _t_now(self):
        if self.backend.acquiring.is_set():
            return time.perf_counter() - self.backend.t0
        ends = [buf.t[buf.n - 1] for buf in self.store.values() if buf.n]
        return max(ends) if ends else 0.0

    def _refresh_plot(self):
        visible = self._visible()
        for key in [k for k in self.lines if k not in visible or k not in self.store]:
            self.lines.pop(key).remove()
            self.legend_keys = None
        try:
            window = max(float(self.window_var.get()), 0.5)
        except ValueError:
            window = 30.0
        t_now = self._t_now()
        x_lo = 0.0 if self.show_all.get() else max(0.0, t_now - window)
        x_hi = max(t_now, 1.0) if self.show_all.get() else max(window, t_now)
        ranges = {}
        axes = {"stim": self.ax_stim, "meas": self.ax_meas, "cur": self.ax_cur}
        styles = {"set": dict(ls="--", lw=1.4), "meas": dict(ls="-", lw=1.3),
                  "model": dict(ls=":", lw=2.4, color="#111111", zorder=4)}
        want_cur = any(axis == "cur" and k in self.store for k, (_, axis, _, _) in visible.items())
        if want_cur != self.ax_cur.get_visible():
            self.ax_cur.set_visible(want_cur)
            self.legend_keys = None
        for key, (label, axis, style, color_key) in visible.items():
            buf = self.store.get(key)
            if buf is None or buf.n == 0:
                continue
            t, v = buf.data()
            i0 = max(np.searchsorted(t, x_lo) - 1, 0)
            t, v = decimate(t[i0:], v[i0:], MAX_PLOT_POINTS)
            ax = axes[axis]
            line = self.lines.get(key)
            if line is None:
                kw = dict(color=self._color(color_key), **styles[style]) if style != "model" else styles[style]
                line, = ax.plot([], [], **kw)
                self.lines[key] = line
                self.legend_keys = None
            line.set_data(t, v)
            line.set_label(label)
            if len(v):
                lo, hi = ranges.get(ax, (np.inf, -np.inf))
                ranges[ax] = (min(lo, float(v.min())), max(hi, float(v.max())))
        labels = tuple((k, ln.get_label()) for k, ln in self.lines.items())
        if self.legend_keys != labels:
            self.legend_keys = labels
            self._layout()
        if not self.freeze.get():
            self.ax_meas.set_xlim(x_lo, x_hi)
            if want_cur:
                lo, hi = ranges.get(self.ax_cur, (-1.0, 1.0))
                pad = max(0.05 * (hi - lo), 0.01)
                self.ax_cur.set_ylim(lo - pad, hi + pad)
            for ax in {self.ax_stim, self.ax_meas}:
                if self.auto_y.get():
                    lo, hi = ranges.get(ax, (0.0, 1.0))
                    pad = max(0.05 * (hi - lo), 0.01)
                    ax.set_ylim(lo - pad, hi + pad)
                else:
                    try:
                        ax.set_ylim(float(self.ymin_var.get()), float(self.ymax_var.get()))
                    except ValueError:
                        pass
        self.canvas.draw_idle()

    def _refresh(self):
        try:
            self._refresh_plot()
            self.acq.refresh(self.store)
            for key, blk in list(self.blocks.items()):
                if blk.removing and key not in self.backend.stimuli:
                    blk.destroy()
                    del self.blocks[key]
                else:
                    blk.refresh()
            if not self.blocks:
                self.empty_hint.pack(anchor="w", pady=6)
            parts = []
            for device in ("STM32", "NI"):
                if self.backend.connected(device):
                    parts.append(f"{device}: {self.dev_stats[device] or 'connected'}")
                else:
                    parts.append(f"{device}: {self.dev_status[device]}")
            self.status_var.set("     |     ".join(parts))
            if self.backend.acquiring.is_set():
                n = sum(1 for k in self._visible() if k in self.store)
                self.acq_var.set(f"● Recording  t = {self._t_now():.1f} s  ·  {n} traces")
            else:
                self.acq_var.set("Stopped" + (f"  ·  {self._t_now():.1f} s recorded" if self.store else ""))
        except Exception as exc:
            self._log_line(f"refresh error: {exc}", "error")
        self.root.after(PLOT_REFRESH_MS, self._refresh)

    # ── saving ──────────────────────────────────────────────────
    def _default_name(self, ext):
        os.makedirs(RESULTS_DIR, exist_ok=True)
        return f"station_{datetime.now():%Y%m%d_%H%M%S}.{ext}"

    def save_plot(self):
        path = filedialog.asksaveasfilename(
            title="Save plot", initialdir=RESULTS_DIR, initialfile=self._default_name("png"),
            defaultextension=".png",
            filetypes=[("PNG image", "*.png"), ("PDF", "*.pdf"), ("SVG", "*.svg")])
        if path:
            self.fig.savefig(path, dpi=150, facecolor="white")
            self.log(f"Plot saved: {path}")

    def save_data(self):
        if not any(buf.n for buf in self.store.values()):
            messagebox.showinfo("Save data", "No data recorded yet. Press Start first.")
            return
        path = filedialog.asksaveasfilename(
            title="Save data", initialdir=RESULTS_DIR, initialfile=self._default_name("csv"),
            defaultextension=".csv", filetypes=[("CSV", "*.csv")])
        if not path:
            return
        visible = self._visible()
        with open(path, "w", newline="", encoding="utf-8-sig") as f:
            f.write("# AIMLAB test station GUI export\n")
            f.write(f"# saved {datetime.now():%Y-%m-%d %H:%M:%S}; update rate {self.update_hz():g} Hz; "
                    f"NI AI {self.backend.ni_mode}"
                    + (f" {self.backend.ni_rate:g} S/s" if self.backend.ni_mode != "Polled" else "") + "\n")
            f.write(f"# ADS131A04 OSR chip1={self.backend.ads_osr[1]} chip2={self.backend.ads_osr[2]}\n")
            for key, blk in self.blocks.items():
                f.write(f"# stimulus {key}: {blk.ch.spec.describe()}\n")
            f.write("# '(set)' traces are commanded DAC/AO values; time is the midpoint of each USB/DAQ call\n")
            w = csv.writer(f)
            w.writerow(["time_s", "trace", "name", "value", "unit"])
            for key in sorted(self.store):
                name = visible.get(key, (key,))[0]
                unit = unit_of(key)
                t, v = self.store[key].data()
                for ti, vi in zip(t, v):
                    w.writerow([f"{ti:.6f}", key, name, f"{vi:.7g}", unit])
        self.log(f"Data saved: {path}  ({sum(b.n for b in self.store.values())} samples, long format)")

    # ── settings / close ────────────────────────────────────────
    def _load_settings(self):
        try:
            with open(self.settings_file, encoding="utf-8") as f:
                return json.load(f)
        except (OSError, ValueError):
            return {}

    def _save_settings(self):
        data = {
            "port": self.port_var.get(), "ni_device": self.dev_var.get(),
            "zero_on_connect": self.zero_on_connect.get(), "update_hz": self.update_hz(),
            "window_s": self.window_var.get(), "split": self.split_var.get(),
            "dac_controller": self.backend.dac_controller, "dac_ext_ref": self.backend.dac_ext_ref,
            "acq": self.acq.state(),
            "bode": self.bode.cfg_dict() if self.bode is not None else self.saved_bode,
            "stimuli": [{"kind": "ni_ao" if blk.ch.kind == "ni_ao" else "dac",
                         "a": blk.ch.a, "b": blk.ch.b, "fields": blk.state()}
                        for blk in self.blocks.values() if not blk.removing],
        }
        try:
            with open(self.settings_file, "w", encoding="utf-8") as f:
                json.dump(data, f, indent=2)
        except OSError as exc:
            print(f"could not save settings: {exc}")

    def on_close(self):
        b = self.backend
        zero = False
        ext = self.instruments is not None and bool(self.instruments.workers)
        if b.connected("STM32") or b.connected("NI") or ext:
            ans = messagebox.askyesnocancel("Close", "Set all DAC and NI AO outputs to 0 V"
                                            + (" and turn the AFG outputs off" if ext else "") + " before closing?")
            if ans is None:
                return
            zero = ans
        self._save_settings()
        if self.bode is not None:
            self.bode.shutdown()
        b.stop()
        if self.instruments is not None:
            self.instruments.shutdown(outputs_off=zero)
        b.shutdown(zero_outputs=zero)
        self.root.destroy()


def main():
    root = tk.Tk()
    StationApp(root)
    root.mainloop()
