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
"""Amplifier Bode window for the station GUI: adaptive sweep with a live plot and live estimates.

Runs bode_engine.BodeEngine in a thread. The NI DAQ and the DAC80508 are reached through the
main window's device threads (StationBackend.run_on), so nothing is opened twice:
  - NI AO plays the sine, NI AI reads OUT (needs the NI DAQ connected in the main window)
  - bias and trim DACs are written through the DAC controller chosen in the main window
"""

import os
import queue
import time
from datetime import datetime
import tkinter as tk
from tkinter import ttk, filedialog, messagebox

import numpy as np
from matplotlib.figure import Figure
from matplotlib.backends.backend_tkagg import FigureCanvasTkAgg, NavigationToolbar2Tk

import backend as bk
import bode_engine as be
import inst_link as ins
import station_gui as sg

STAGE_COLORS = {"passband": "#8c8c8c", "coarse": "#2f4b7c", "explore": "#17becf", "focus": "#ff7f0e",
                "adaptive": "#ff7f0e"}
ADAPTIVE_STAGES = ("explore", "focus", "adaptive")
GP_COLOR, NEXT_COLOR, F3_COLOR = "#1f77b4", "#7b3fa0", "#d62728"
RANGE_TEXT = {"bracket": "around the −3 dB bracket", "full": "whole sweep range"}
FORM_TEXT = {"gated": "σ·(1 + λ·slope)", "additive": "σ + λ·slope"}
FORMULA = {
    "two_phase": "4a explore:  argmax [ {explore} ]\n"
                 "4b −3 dB focus:  argmax [ σn/max σn + γ·exp(−(μn − target)²/2w²) ]",
    "poster": "next u = argmax [ σn/max σn  +  λ·|dμn/du| / max  +  γ·exp(−(μn − target)² / 2w²) ]     u = log10 f",
    "target": "next u = argmax [ σn(u)/max σn  +  λ·exp(−(μn(u) − target)² / 2 dB²) ]",
    "ax": "Ax / BoTorch: minimise (gain − target)²",
}


def si(v):
    return ins.fmt_si(v, "", 4).replace(" ", "").replace("µ", "u")


def parse_list(text):
    return tuple(ins.parse_si(x) for x in text.replace(";", ",").split(",") if x.strip())


class BodeWindow:
    def __init__(self, app):
        self.app = app
        self.win = tk.Toplevel(app.root)
        self.win.title("Amplifier Bode — adaptive sweep")
        self.win.geometry("1520x930")
        self.win.configure(background=sg.BG)
        self.win.protocol("WM_DELETE_WINDOW", self.hide)
        self.events = queue.Queue()
        self.engine = None
        self.run_cfg = None
        self._reset_state()
        self._draw_job = None
        self.v = {}

        self._build_toolbar()
        main = ttk.PanedWindow(self.win, orient="horizontal")
        main.pack(fill="both", expand=True, padx=10, pady=(0, 10))
        left = sg.ScrollFrame(main, width=380)
        right = ttk.Frame(main, style="App.TFrame")
        main.add(left, weight=0)
        main.add(right, weight=1)
        self._build_form(left.interior)
        self._build_right(right)
        saved = dict(getattr(app, "saved_bode", {}) or {})
        if saved.get("refiner") == "poster" and "explore_n" not in saved:
            saved["refiner"] = "two_phase"            # settings from before the two-phase rule existed
        if "explore_form" not in saved:
            saved.pop("explore_range", None)          # older default (bracket): explore the whole axis now
        self.load_cfg(be.BodeConfig.from_dict(saved))
        self._redraw()
        self.win.after(100, self._poll)

    def _reset_state(self):
        self.rows, self.dense, self.dc_rows, self.singles = [], None, None, []
        self.est, self.acq, self.target, self.g0, self.bracket = None, None, None, None, None
        self.stage, self.t_start, self.summary = "idle", None, None

    # ════════════════════════════════════════════════════════════
    # Layout
    # ════════════════════════════════════════════════════════════
    def _build_toolbar(self):
        bar = ttk.Frame(self.win, style="App.TFrame", padding=(12, 10, 12, 8))
        bar.pack(fill="x")
        self.run_btn = ttk.Button(bar, text="▶  Run sweep", style="Accent.TButton", command=lambda: self.start("sweep"))
        self.run_btn.pack(side="left")
        self.stop_btn = ttk.Button(bar, text="■  Stop", command=self.stop, state="disabled")
        self.stop_btn.pack(side="left", padx=4)
        self.bias_btn = ttk.Button(bar, text="Bias + trim only", command=lambda: self.start("bias"))
        self.bias_btn.pack(side="left", padx=(14, 4))
        ttk.Label(bar, text="One frequency", style="App.TLabel").pack(side="left", padx=(14, 4))
        self.one_f = tk.StringVar(value="1k")
        ttk.Entry(bar, textvariable=self.one_f, width=7).pack(side="left")
        ttk.Label(bar, text="Hz", style="App.TLabel").pack(side="left", padx=(2, 4))
        self.one_btn = ttk.Button(bar, text="Measure", command=self._one)
        self.one_btn.pack(side="left")
        ttk.Button(bar, text="Save results…", command=self.save_as).pack(side="right")
        ttk.Button(bar, text="Defaults", command=lambda: self.load_cfg(be.BodeConfig())).pack(side="right", padx=6)
        self.status = tk.StringVar(value="Set the parameters, then Run sweep.")
        self.status_lbl = ttk.Label(bar, textvariable=self.status, style="Status.TLabel")
        self.status_lbl.pack(side="left", padx=16)

    def _var(self, name, kind=str):
        if name not in self.v:
            self.v[name] = tk.BooleanVar() if kind is bool else tk.StringVar()
        return self.v[name]

    def _grid(self, lf, r, label, name, width=9, values=None, unit="", readonly=False, span=1):
        ttk.Label(lf, text=label).grid(row=r, column=0, sticky="w", pady=2, padx=(0, 6))
        var = self._var(name)
        if values is not None:
            w = ttk.Combobox(lf, textvariable=var, values=values, width=width,
                             state="readonly" if readonly else "normal")
        else:
            w = ttk.Entry(lf, textvariable=var, width=width)
        w.grid(row=r, column=1, columnspan=span, sticky="w", pady=2)
        if unit:
            ttk.Label(lf, text=unit, style="Hint.TLabel").grid(row=r, column=2, sticky="w", padx=(4, 0))
        var.trace_add("write", lambda *_: self._update_info())
        return w

    def _build_form(self, root):
        pad = dict(fill="x", padx=(2, 8), pady=(0, 8))
        # ── DUT and wiring
        lf = ttk.LabelFrame(root, text=" DUT and wiring ", padding=(10, 4, 10, 8))
        lf.pack(**pad)
        self._grid(lf, 0, "DUT name", "dut", 12, span=2)
        self._grid(lf, 1, "NI AO (sine)", "ao_ch", 7, values=("0", "1"), readonly=True, unit="through Ra")
        self._grid(lf, 2, "NI AI on OUT", "ai_out", 7, values=[str(i) for i in range(8)], readonly=True)
        self._grid(lf, 3, "NI AI on input", "ai_in", 7, values=["none"] + [str(i) for i in range(8)], readonly=True,
                   unit="none: AO sine")
        ttk.Label(lf, text="Bias DAC (chip, ch)").grid(row=4, column=0, sticky="w", pady=2)
        f = ttk.Frame(lf)
        f.grid(row=4, column=1, columnspan=2, sticky="w")
        for name, hi in (("bias_chip", 5), ("bias_ch", 8)):
            sb = ttk.Spinbox(f, from_=1, to=hi, textvariable=self._var(name), width=3)
            sb.pack(side="left", padx=(0, 4))
            self.v[name].trace_add("write", lambda *_: self._update_info())
        ttk.Label(f, text="Rb end", style="Hint.TLabel").pack(side="left")
        ttk.Checkbutton(lf, text="Trim DAC", variable=self._var("use_trim", bool),
                        command=self._update_info).grid(row=5, column=0, sticky="w", pady=2)
        f = ttk.Frame(lf)
        f.grid(row=5, column=1, columnspan=2, sticky="w")
        for name, hi in (("trim_chip", 5), ("trim_ch", 8)):
            sb = ttk.Spinbox(f, from_=1, to=hi, textvariable=self._var(name), width=3)
            sb.pack(side="left", padx=(0, 4))
            self.v[name].trace_add("write", lambda *_: self._update_info())
        ttk.Label(f, text="R1 end", style="Hint.TLabel").pack(side="left")
        self._grid(lf, 6, "Bias V", "v_bias", 7, unit="V")
        self._grid(lf, 7, "AO amplitude", "ao_amplitude", 7, unit="V peak")
        self.ctrl_lbl = tk.StringVar()
        ttk.Label(lf, textvariable=self.ctrl_lbl, style="Hint.TLabel", wraplength=330, justify="left").grid(
            row=8, column=0, columnspan=3, sticky="w", pady=(4, 0))

        # ── circuit
        lf = ttk.LabelFrame(root, text=" Circuit (non-inverting) ", padding=(10, 4, 10, 8))
        lf.pack(**pad)
        self._grid(lf, 0, "R1  IN− → trim DAC", "r1", 8, unit="Ω")
        self._grid(lf, 1, "R2  IN− → OUT", "r2", 8, unit="Ω")
        self._grid(lf, 2, "Ra  AO → IN+", "ra", 8, unit="Ω")
        self._grid(lf, 3, "Rb  IN+ → bias DAC", "rb", 8, unit="Ω")
        self._grid(lf, 4, "Datasheet GBW", "gbw_datasheet", 8, unit="Hz")
        self.info = tk.StringVar()
        self.info_lbl = ttk.Label(lf, textvariable=self.info, style="Hint.TLabel", wraplength=330, justify="left")
        self.info_lbl.grid(row=5, column=0, columnspan=3, sticky="w", pady=(4, 0))

        # ── sweep
        lf = ttk.LabelFrame(root, text=" Sweep (stages 1–2) ", padding=(10, 4, 10, 8))
        lf.pack(**pad)
        self._grid(lf, 0, "Passband points", "passband_hz", 14, span=2)
        self._grid(lf, 1, "Coarse start", "coarse_start", 8, unit="Hz")
        self._grid(lf, 2, "Coarse stop", "coarse_stop", 8, unit="Hz")
        self._grid(lf, 3, "Coarse points", "coarse_n", 8)
        ttk.Checkbutton(lf, text="DC transfer first (±40 mV at IN+)", variable=self._var("dc_sweep", bool)).grid(
            row=4, column=0, columnspan=3, sticky="w", pady=(4, 0))
        f = ttk.Frame(lf)
        f.grid(row=5, column=0, columnspan=3, sticky="w", pady=2)
        ttk.Checkbutton(f, text="Dense reference sweep after, points", variable=self._var("dense", bool)).pack(side="left")
        ttk.Entry(f, textvariable=self._var("dense_n"), width=5).pack(side="left", padx=4)

        # ── adaptive
        lf = ttk.LabelFrame(root, text=" Adaptive refinement (stage 4) ", padding=(10, 4, 10, 8))
        lf.pack(**pad)
        self._grid(lf, 0, "Rule", "refiner", 24, values=list(be.REFINERS.values()), readonly=True, span=2)
        self.rule_w = {
            "two": [self._grid(lf, 1, "4a Explore points", "explore_n", 8, unit="uncertainty"),
                    self._grid(lf, 2, "Explore score", "explore_form", 22, values=list(FORM_TEXT.values()),
                               readonly=True, span=2),
                    self._grid(lf, 3, "Explore range", "explore_range", 22, values=list(RANGE_TEXT.values()),
                               readonly=True, span=2),
                    self._grid(lf, 4, "4b Focus points", "focus_n", 8, unit="σ + γ·−3 dB")],
            "one": [self._grid(lf, 5, "Adaptive points", "bo_n", 8),
                    self._grid(lf, 6, "Search range", "adaptive_range", 22, values=list(RANGE_TEXT.values()),
                               readonly=True, span=2)]}
        self._grid(lf, 7, "λ  response change", "lam", 8)
        self.gamma_w = [self._grid(lf, 8, "γ  near −3 dB", "gamma", 8, unit="0 = off"),
                        self._grid(lf, 9, "w  −3 dB width", "target_width_db", 8, unit="dB")]
        self._grid(lf, 10, "Min spacing", "min_spacing_dec", 8, unit="dec")
        self.formula = tk.StringVar()
        ttk.Label(lf, textvariable=self.formula, style="Hint.TLabel", wraplength=340, justify="left").grid(
            row=11, column=0, columnspan=3, sticky="w", pady=(4, 0))
        ttk.Label(root, style="Hint.TLabel", wraplength=350, justify="left", text=(
            "Settings are kept with the main window's settings. Stage 0 sets both DACs to the bias, reads OUT "
            "and trims the offset; the sweep stops if OUT is outside 0.8–4.2 V. Results (CSV + PNG) are saved "
            "automatically at the end of a sweep.")).pack(fill="x", padx=4, pady=(0, 10))

    def _build_right(self, root):
        # estimates
        card = ttk.LabelFrame(root, text=" Live estimates ", padding=(10, 4, 10, 6))
        card.pack(fill="x", pady=(0, 6))
        self.ev = {}
        items = [("stage", "Stage"), ("n", "Points"), ("g0", "Passband G0"), ("f3", "f−3dB (GP median)"),
                 ("ci", "95% interval"), ("fit", "Single-pole fit"), ("gbw", "GBW"), ("tau", "ADC delay τ"),
                 ("next", "Next frequency"), ("dc", "OUT at DC"), ("time", "Elapsed")]
        for i, (key, label) in enumerate(items):
            r, c = divmod(i, 6)
            cell = ttk.Frame(card)
            cell.grid(row=r, column=c, sticky="nw", padx=(0, 18), pady=2)
            ttk.Label(cell, text=label, style="Hint.TLabel").pack(anchor="w")
            self.ev[key] = tk.StringVar(value="--")
            ttk.Label(cell, textvariable=self.ev[key], font=(sg.FONT, 11, "bold")).pack(anchor="w")
        nb = ttk.Notebook(root)
        nb.pack(fill="both", expand=True)
        self.nb = nb

        # live Bode
        tab = ttk.Frame(nb)
        nb.add(tab, text="Live Bode")
        self.fig = Figure(figsize=(9, 7), dpi=100)
        gs = self.fig.add_gridspec(3, 1, height_ratios=[3, 1.6, 1.5], hspace=0.14)
        self.axg = self.fig.add_subplot(gs[0])
        self.axp = self.fig.add_subplot(gs[1], sharex=self.axg)
        self.axa = self.fig.add_subplot(gs[2], sharex=self.axg)
        self.fig.subplots_adjust(left=0.08, right=0.98, top=0.95, bottom=0.07)
        self.canvas = FigureCanvasTkAgg(self.fig, master=tab)
        tb = NavigationToolbar2Tk(self.canvas, tab, pack_toolbar=False)
        tb.update()
        tb.pack(side="bottom", fill="x")
        self.canvas.get_tk_widget().pack(fill="both", expand=True)

        # DC transfer
        tab = ttk.Frame(nb)
        nb.add(tab, text="DC transfer")
        self.fig_dc = Figure(figsize=(6, 5), dpi=100)
        self.ax_dc = self.fig_dc.add_subplot(1, 1, 1)
        self.fig_dc.subplots_adjust(left=0.12, right=0.97, top=0.9, bottom=0.12)
        self.canvas_dc = FigureCanvasTkAgg(self.fig_dc, master=tab)
        self.canvas_dc.get_tk_widget().pack(fill="both", expand=True)

        # points table
        tab = ttk.Frame(nb)
        nb.add(tab, text="Points")
        cols = ("n", "stage", "f", "gain", "phase", "amp", "dc", "min", "max", "r2")
        heads = ("#", "Stage", "Frequency (Hz)", "Gain (dB)", "Phase raw (°)", "OUT pk (V)", "OUT DC (V)",
                 "OUT min", "OUT max", "Fit r²")
        self.tree = ttk.Treeview(tab, columns=cols, show="headings")
        for c, h, w in zip(cols, heads, (40, 80, 110, 80, 90, 80, 80, 70, 70, 70)):
            self.tree.heading(c, text=h)
            self.tree.column(c, width=w, anchor="e" if c not in ("stage",) else "w")
        self.tree.tag_configure("bad", foreground=sg.DANGER)
        sb = ttk.Scrollbar(tab, orient="vertical", command=self.tree.yview)
        self.tree.configure(yscrollcommand=sb.set)
        self.tree.pack(side="left", fill="both", expand=True)
        sb.pack(side="right", fill="y")

        # log
        tab = ttk.Frame(nb)
        nb.add(tab, text="Log")
        self.logbox = tk.Text(tab, height=10, font=("Consolas", 9), background="#0f1720", foreground="#d6e2ec",
                              insertbackground="white", relief="flat")
        self.logbox.tag_configure("error", foreground="#ff8a7a")
        self.logbox.tag_configure("warn", foreground="#ffd27a")
        self.logbox.pack(fill="both", expand=True)

    # ════════════════════════════════════════════════════════════
    # Config <-> form
    # ════════════════════════════════════════════════════════════
    def load_cfg(self, cfg):
        v = self.v
        v["dut"].set(cfg.dut)
        v["ao_ch"].set(str(cfg.ao_ch))
        v["ai_out"].set(str(cfg.ai_out))
        v["ai_in"].set("none" if cfg.single else str(cfg.ai_in))
        v["bias_chip"].set(str(cfg.bias_dac[0]))
        v["bias_ch"].set(str(cfg.bias_dac[1]))
        v["use_trim"].set(cfg.use_trim)
        v["trim_chip"].set(str(cfg.trim_dac[0]))
        v["trim_ch"].set(str(cfg.trim_dac[1]))
        v["v_bias"].set(f"{cfg.v_bias:g}")
        v["ao_amplitude"].set(f"{cfg.ao_amplitude:g}")
        for k in ("r1", "r2", "ra", "rb", "gbw_datasheet", "coarse_start", "coarse_stop"):
            v[k].set(si(getattr(cfg, k)))
        v["passband_hz"].set(", ".join(si(x) for x in cfg.passband_hz))
        v["coarse_n"].set(str(cfg.coarse_n))
        v["dc_sweep"].set(cfg.dc_sweep)
        v["dense"].set(cfg.dense)
        v["dense_n"].set(str(cfg.dense_n))
        v["refiner"].set(be.REFINERS.get(cfg.refiner, be.REFINERS["two_phase"]))
        v["lam"].set(f"{cfg.lam:g}")
        v["gamma"].set(f"{cfg.gamma:g}")
        v["target_width_db"].set(f"{cfg.target_width_db:g}")
        v["bo_n"].set(str(cfg.bo_n))
        v["explore_n"].set(str(cfg.explore_n))
        v["focus_n"].set(str(cfg.focus_n))
        v["explore_range"].set(RANGE_TEXT.get(cfg.explore_range, RANGE_TEXT["full"]))
        v["explore_form"].set(FORM_TEXT.get(cfg.explore_form, FORM_TEXT["gated"]))
        v["min_spacing_dec"].set(f"{cfg.min_spacing_dec:g}")
        v["adaptive_range"].set(RANGE_TEXT.get(cfg.adaptive_range, RANGE_TEXT["bracket"]))
        self._update_info()

    def read_cfg(self):
        """Form -> BodeConfig; raises ValueError with a readable message."""
        v = self.v

        def num(name, kind=float, lo=None, hi=None):
            try:
                x = ins.parse_si(v[name].get()) if kind is float else int(v[name].get())
            except ValueError:
                raise ValueError(f"{name}: '{v[name].get()}' is not a number")
            if (lo is not None and x < lo) or (hi is not None and x > hi):
                raise ValueError(f"{name} must be between {lo} and {hi}")
            return x
        refiner = next((k for k, t in be.REFINERS.items() if t == v["refiner"].get()), "two_phase")
        rng = next((k for k, t in RANGE_TEXT.items() if t == v["adaptive_range"].get()), "bracket")
        erng = next((k for k, t in RANGE_TEXT.items() if t == v["explore_range"].get()), "full")
        eform = next((k for k, t in FORM_TEXT.items() if t == v["explore_form"].get()), "gated")
        try:
            passband = parse_list(v["passband_hz"].get())
        except ValueError:
            raise ValueError("passband points: use a list like 100, 200, 500")
        if not passband:
            raise ValueError("give at least one passband frequency")
        cfg = be.BodeConfig(
            dut=v["dut"].get().strip() or "DUT", ao_ch=int(v["ao_ch"].get()), ai_out=int(v["ai_out"].get()),
            ai_in=-1 if v["ai_in"].get() == "none" else int(v["ai_in"].get()),
            bias_dac=(num("bias_chip", int, 1, 5), num("bias_ch", int, 1, 8)),
            trim_dac=(num("trim_chip", int, 1, 5), num("trim_ch", int, 1, 8)), use_trim=v["use_trim"].get(),
            v_bias=num("v_bias", float, 0.2, 4.8), ao_amplitude=num("ao_amplitude", float, 0.001, 5.0),
            r1=num("r1", float, 1e-3), r2=num("r2", float, 0), ra=num("ra", float, 1e-3), rb=num("rb", float, 1e-3),
            gbw_datasheet=num("gbw_datasheet", float, 1), passband_hz=passband,
            coarse_start=num("coarse_start", float, 1, 125e3), coarse_stop=num("coarse_stop", float, 1, 125e3),
            coarse_n=num("coarse_n", int, 2, 200), bo_n=num("bo_n", int, 0, 200), refiner=refiner,
            lam=num("lam", float, 0), gamma=num("gamma", float, 0), target_width_db=num("target_width_db", float, 0.05),
            min_spacing_dec=num("min_spacing_dec", float, 0, 1), adaptive_range=rng, explore_range=erng, explore_form=eform,
            explore_n=num("explore_n", int, 0, 200), focus_n=num("focus_n", int, 0, 200),
            dc_sweep=v["dc_sweep"].get(), dense=v["dense"].get(), dense_n=num("dense_n", int, 2, 400))
        if cfg.coarse_stop <= cfg.coarse_start:
            raise ValueError("coarse stop must be above coarse start")
        if not cfg.single and cfg.ai_in == cfg.ai_out:
            raise ValueError("the input and OUT AI channels must differ")
        if cfg.use_trim and tuple(cfg.trim_dac) == tuple(cfg.bias_dac):
            raise ValueError("bias and trim DAC are the same channel (untick Trim DAC to share it)")
        return cfg

    def cfg_dict(self):
        try:
            return self.read_cfg().to_dict()
        except ValueError:
            return getattr(self.app, "saved_bode", {})

    def _update_info(self):
        if not all(k in self.v for k in ("r1", "r2", "ra", "rb", "gbw_datasheet", "ao_amplitude", "v_bias")):
            return
        try:
            r1, r2, ra, rb = (ins.parse_si(self.v[k].get()) for k in ("r1", "r2", "ra", "rb"))
            gbw, amp, vb = (ins.parse_si(self.v[k].get()) for k in ("gbw_datasheet", "ao_amplitude", "v_bias"))
            g = 1 + r2 / r1
            vin = amp * rb / (ra + rb)
            vout = vin * g
            room = min(vb, 5.0 - vb) - 0.1
            txt = (f"G = 1 + R2/R1 = {g:.4g} ({20 * np.log10(g):.1f} dB).  IN+ = {ins.fmt_si(vin, 'V', 3)} pk, "
                   f"OUT ≈ {vout:.3g} V pk in the passband.  Expected f−3dB ≈ GBW/G = {ins.fmt_si(gbw / g, 'Hz', 3)}.")
            if vout > room:
                txt += f"  ⚠ OUT would clip (only {room:.2f} V of room around {vb:g} V): lower the AO amplitude."
            self.info.set(txt)
        except (ValueError, ZeroDivisionError):
            self.info.set("(check the resistor values)")
        ctrl = self.app.backend.dac_controller
        self.ctrl_lbl.set(f"DAC80508 written through {ctrl} (set in the main window). "
                          + "Needs the NI DAQ" + (" and the STM32" if ctrl == "STM32" else "") + " connected.")
        if "refiner" in self.v and "lam" in self.v:
            refiner = next((k for k, t in be.REFINERS.items() if t == self.v["refiner"].get()), "two_phase")
            g = lambda k: self.v[k].get() if k in self.v else "?"      # noqa: E731
            lgw = f"\nλ = {g('lam')},  γ = {g('gamma')},  w = {g('target_width_db')} dB"
            extra = {"two_phase": lgw, "poster": lgw, "target": f"\nλ = {g('lam')}", "ax": ""}[refiner]
            form = next((k for k, t in FORM_TEXT.items() if t == g("explore_form")), "gated")
            explore = be.PHASE_TEXT["explore_add" if form == "additive" else "explore"]
            self.formula.set(FORMULA[refiner].replace("{explore}", explore) + extra)
            for w in getattr(self, "gamma_w", []):
                w.configure(state="normal" if refiner in ("poster", "two_phase") else "disabled")
            for key, widgets in getattr(self, "rule_w", {}).items():
                on = (key == "two") == (refiner == "two_phase")
                for w in widgets:
                    w.configure(state=("readonly" if isinstance(w, ttk.Combobox) else "normal") if on else "disabled")

    # ════════════════════════════════════════════════════════════
    # Run control
    # ════════════════════════════════════════════════════════════
    def running(self):
        return self.engine is not None and self.engine.is_alive()

    def _one(self):
        try:
            f = ins.parse_si(self.one_f.get())
        except ValueError:
            messagebox.showerror("One frequency", "Enter a frequency, e.g. 1k", parent=self.win)
            return
        self.start(("one", f))

    def start(self, mode):
        if self.running():
            return
        try:
            cfg = self.read_cfg()
        except ValueError as exc:
            messagebox.showerror("Bode settings", str(exc), parent=self.win)
            return
        app, b = self.app, self.app.backend
        dac_dev = "STM32" if b.dac_controller == "STM32" else "NI"
        need = ["NI"] + (["STM32"] if dac_dev == "STM32" else [])
        missing = [d for d in need if not b.connected(d)]
        if missing:
            messagebox.showerror("Bode", "Connect " + " and ".join(missing) + " in the main window first.",
                                 parent=self.win)
            return
        if b.acquiring.is_set():
            if not messagebox.askyesno("Bode", "The main window is acquiring, which uses the same NI DAQ.\n"
                                       "Stop the acquisition and run the Bode measurement?", parent=self.win):
                return
            app.stop()
        clash = []
        dacs = {tuple(cfg.bias_dac)} | ({cfg.trim} if cfg.trim else set())
        for ch in b.stimuli_snapshot():
            if (ch.kind == "ni_ao" and ch.a == cfg.ao_ch) or (ch.kind != "ni_ao" and (ch.a, ch.b) in dacs):
                clash.append(ch.key)
        if clash:
            messagebox.showerror("Bode", "These stimulus blocks in the main window drive the same outputs:\n  "
                                 + "\n  ".join(clash) + "\nRemove them (✕) first.", parent=self.win)
            return

        def run_ni(fn):
            return b.run_on("NI", lambda w: fn(w.dev))

        def set_dac(chip, ch, v):
            def job(w):
                with bk.quiet():
                    if dac_dev == "STM32":
                        ok = w.dac.set_voltage(chip, ch, v)
                    else:
                        if not w.dac_ready:
                            w._dac_init()
                        ok = w.nidac.set_voltage(chip, ch, v)
                if ok is False:
                    raise RuntimeError(f"DAC {chip}_{ch}: write of {v:.4f} V rejected")
            b.run_on(dac_dev, job)

        bench = be.NIBench(cfg, run_ni)
        if mode == "sweep":
            self._reset_state()
            self.run_cfg = cfg
            for item in self.tree.get_children():
                self.tree.delete(item)
            self.nb.select(0)
        elif self.run_cfg is None:
            self.run_cfg = cfg
        self.t_start = time.perf_counter()
        self.app.saved_bode = cfg.to_dict()
        self.engine = be.BodeEngine(cfg, bench, set_dac, lambda k, d: self.events.put((k, d)), mode=mode)
        self.engine.start()
        self._set_running(True)
        what = f"one frequency ({si(mode[1])}Hz)" if isinstance(mode, tuple) else \
            {"sweep": "Bode sweep", "bias": "bias + trim"}[mode]
        self._log(f"── {what} started  ({cfg.dut}, AO{cfg.ao_ch} → ai{cfg.ai_out}, bias DAC "
                  f"{cfg.bias_dac[0]}_{cfg.bias_dac[1]}" + (f", trim DAC {cfg.trim[0]}_{cfg.trim[1]}" if cfg.trim else "")
                  + f", rule: {be.REFINERS[cfg.refiner]}, λ = {cfg.lam:g}"
                  + (f", γ = {cfg.gamma:g}, w = {cfg.target_width_db:g} dB" if cfg.refiner in ("poster", "two_phase")
                     else "")
                  + (f", {cfg.explore_n} explore + {cfg.focus_n} focus" if cfg.refiner == "two_phase" else "") + ")")
        self.status.set(f"{what} running…")
        self._redraw()

    def stop(self):
        if self.running():
            self.engine.stop()
            self.status.set("Stopping after the current point…")

    def _set_running(self, on):
        for w in (self.run_btn, self.bias_btn, self.one_btn):
            w.configure(state="disabled" if on else "normal")
        self.stop_btn.configure(state="normal" if on else "disabled")

    # ════════════════════════════════════════════════════════════
    # Events
    # ════════════════════════════════════════════════════════════
    def _poll(self):
        redraw = False
        try:
            for _ in range(200):
                kind, data = self.events.get_nowait()
                redraw |= self._handle(kind, data)
        except queue.Empty:
            pass
        if self.running() and self.t_start is not None:
            self.ev["time"].set(f"{time.perf_counter() - self.t_start:.1f} s")
        if redraw:
            self._schedule()
        self.win.after(100, self._poll)

    def _handle(self, kind, d):
        if kind == "log":
            self._log(d)
        elif kind == "stage":
            self.stage = d
            self.ev["stage"].set(d)
        elif kind == "bias":
            self.ev["dc"].set(f"{d:.3f} V")
        elif kind == "point":
            self.rows.append(d)
            self._add_row(d)
            self.ev["n"].set(str(len(self.rows)))
            return True
        elif kind == "estimate":
            self.est = d
            self._show_estimate(d)
            return True
        elif kind == "acq":
            self.acq = d
            self.ev["next"].set(ins.fmt_si(d["next_hz"], "Hz", 4))
            return True
        elif kind == "target":
            self.g0, self.target = d
            self.ev["g0"].set(f"{self.g0:.2f} dB ({10 ** (self.g0 / 20):.1f} V/V)")
            return True
        elif kind == "bracket":
            self.bracket = d
            return True
        elif kind == "phase":
            for r, p in zip(self.rows, d):
                r["phase_deg"] = p
            return True
        elif kind == "dc":
            self.dc_rows = d
            self._draw_dc()
        elif kind == "dense":
            self.dense = d
            return True
        elif kind == "one":
            self.singles.append(d)
            self._add_row(d)
            self._log(f"one frequency {d['frequency_hz']:.1f} Hz: gain {d['gain_db']:.3f} dB, phase "
                      f"{d['phase_raw_deg']:.2f}° (raw), OUT {d['amp_out_v']:.3f} V pk around {d['dc_out_v']:.3f} V "
                      f"(min {d['out_min_v']:.3f}, max {d['out_max_v']:.3f}), r² {d['r2_out']:.4f}")
            return True
        elif kind == "done":
            self._finish(d)
            return True
        elif kind == "stopped":
            self._log("Stopped.", "warn")
            self.status.set("Stopped.")
            self._set_running(False)
            self.acq = None
            return True
        elif kind == "error":
            self._log(f"Error: {d}", "error")
            self.status.set(f"⚠ {d}")
            self._set_running(False)
            messagebox.showerror("Bode", d, parent=self.win)
        return False

    def _add_row(self, r):
        bad = r["r2_out"] < 0.98 or r["out_min_v"] < 0.15 or r["out_max_v"] > 4.85
        vals = (r.get("n", ""), r.get("stage", ""), f"{r['frequency_hz']:.1f}", f"{r['gain_db']:.3f}",
                f"{r['phase_raw_deg']:.2f}", f"{r['amp_out_v']:.4f}", f"{r['dc_out_v']:.3f}", f"{r['out_min_v']:.3f}",
                f"{r['out_max_v']:.3f}", f"{r['r2_out']:.4f}")
        self.tree.insert("", "end", values=vals, tags=("bad",) if bad else ())
        self.tree.yview_moveto(1.0)
        if bad:
            self._log(f"  check point {r['frequency_hz']:.0f} Hz: fit r² {r['r2_out']:.3f}, OUT "
                      f"{r['out_min_v']:.2f}–{r['out_max_v']:.2f} V (clipping or not a clean sine?)", "warn")

    def _show_estimate(self, e):
        if "f3" in e:
            f3, lo, hi = e["f3"]
            self.ev["f3"].set(ins.fmt_si(f3, "Hz", 4))
            self.ev["ci"].set(f"{ins.fmt_si(lo, '', 4)}–{ins.fmt_si(hi, 'Hz', 4)}  (±{(hi - lo) / 2 / f3 * 100:.2f}%)")
        if "fit" in e:
            g, fp, tau = e["fit"]
            self.ev["fit"].set(f"G {g:.1f}, fp {ins.fmt_si(fp, 'Hz', 4)}")
            self.ev["gbw"].set(ins.fmt_si(g * fp, "Hz", 4))
            self.ev["tau"].set(f"{tau * 1e6:.2f} µs" if self.run_cfg and self.run_cfg.single else "--")

    def _finish(self, summary):
        self._set_running(False)
        if summary is None:                       # bias-only or one-frequency job
            self.status.set("Done.")
            return
        self.summary = summary
        self.ev["stage"].set("done")
        self.ev["next"].set("--")
        self.status.set(f"Done: f−3dB {ins.fmt_si(summary['f3db_hz'], 'Hz', 4)}, GBW "
                        f"{ins.fmt_si(summary['gbw_hz'], 'Hz', 4)}, {summary['n']} points in "
                        f"{summary['duration_s']:.1f} s.")
        try:
            folder = os.path.join(sg.RESULTS_DIR, "bode")
            os.makedirs(folder, exist_ok=True)
            base = os.path.join(folder, f"{self.run_cfg.dut}_bode_{datetime.now():%Y%m%d_%H%M%S}")
            self._save(base)
        except Exception as exc:
            self._log(f"could not save results: {exc}", "error")

    def _save(self, base):
        be.save_csv(self.rows, self.summary, self.run_cfg, base + ".csv")
        be.save_plot(self.rows, self.dense, self.dc_rows, self.summary, self.run_cfg, base + ".png")
        self.fig.savefig(base + "_live.png", dpi=130, facecolor="white")
        self._log(f"Saved {base}.csv, .png (report) and _live.png (this view)")
        self.app.log(f"[Bode] results saved: {base}.csv / .png")

    def save_as(self):
        if not self.rows or self.summary is None:
            messagebox.showinfo("Save results", "Run a full sweep first.", parent=self.win)
            return
        path = filedialog.asksaveasfilename(
            parent=self.win, title="Save Bode results", initialdir=os.path.join(sg.RESULTS_DIR, "bode"),
            initialfile=f"{self.run_cfg.dut}_bode_{datetime.now():%Y%m%d_%H%M%S}.csv", defaultextension=".csv",
            filetypes=[("CSV", "*.csv")])
        if path:
            self._save(os.path.splitext(path)[0])

    def _log(self, text, tag=None):
        if tag is None and text.lower().startswith(("error", "could not")):
            tag = "error"
        self.logbox.insert("end", f"{datetime.now():%H:%M:%S}  {text}\n", (tag,) if tag else ())
        self.logbox.see("end")
        if tag == "error":
            self.app.log(f"[Bode] {text}", "error")

    # ════════════════════════════════════════════════════════════
    # Drawing
    # ════════════════════════════════════════════════════════════
    def _schedule(self):
        if self._draw_job is None:
            self._draw_job = self.win.after(120, self._redraw)

    def _redraw(self):
        self._draw_job = None
        cfg = self.run_cfg or be.BodeConfig()
        axg, axp, axa = self.axg, self.axp, self.axa
        for ax in (axg, axp, axa):
            ax.clear()
        f_lo = min(list(cfg.passband_hz) + [cfg.coarse_start]) / 1.25
        f_hi = cfg.coarse_stop * 1.25
        e, rows = self.est, self.rows
        fit = e.get("fit") if e else None
        tau = fit[2] if fit and cfg.single else 0.0

        # ── gain
        if e is not None:
            fu = 10 ** e["u"]
            axg.fill_between(fu, e["mean"] - 1.96 * e["sd"], e["mean"] + 1.96 * e["sd"], color=GP_COLOR, alpha=0.15,
                             lw=0, label="GP 95% interval")
            axg.plot(fu, e["mean"], color=GP_COLOR, lw=1.6, label="GP mean")
        if fit:
            fu = np.geomspace(f_lo, f_hi, 200)
            h = fit[0] / (1 + 1j * fu / fit[1])
            axg.plot(fu, 20 * np.log10(np.abs(h)), ":", color="k", lw=1.2, label="single-pole fit")
            axp.plot(fu, np.degrees(np.angle(h)), ":", color="k", lw=1.2)
        if self.dense:
            axg.plot([d["frequency_hz"] for d in self.dense], [d["gain_db"] for d in self.dense], "-", color="#c8c8c8",
                     lw=4, zorder=1, label=f"dense sweep ({len(self.dense)})")
            axp.plot([d["frequency_hz"] for d in self.dense], [d["phase_deg"] for d in self.dense], "-",
                     color="#c8c8c8", lw=4, zorder=1)
        for stage, col in STAGE_COLORS.items():
            sel = [r for r in rows if r["stage"] == stage]
            if sel:
                f = np.array([r["frequency_hz"] for r in sel])
                axg.plot(f, [r["gain_db"] for r in sel], "o", color=col, ms=6, mec="white", mew=0.8, zorder=5,
                         label=f"{stage} ({len(sel)})")
                ph = [r["phase_deg"] if self.summary else be.wrap(r["phase_raw_deg"] - 360 * r["frequency_hz"] * tau)
                      for r in sel]
                axp.plot(f, ph, "o", color=col, ms=5, mec="white", mew=0.8, zorder=5)
        if self.singles:
            axg.plot([r["frequency_hz"] for r in self.singles], [r["gain_db"] for r in self.singles], "*",
                     color="#2ca02c", ms=11, zorder=6, label="one-frequency")
            axp.plot([r["frequency_hz"] for r in self.singles], [r["phase_raw_deg"] for r in self.singles], "*",
                     color="#2ca02c", ms=10, zorder=6)
        if self.target is not None:
            axg.axhline(self.target, color=F3_COLOR, ls="--", lw=1)
            axg.text(f_lo * 1.08, self.target - 0.6, f"−3 dB target {self.target:.2f} dB", color=F3_COLOR, fontsize=8,
                     va="top")
        title = f"{cfg.dut}: G = {cfg.g_nominal:.4g} nominal"
        if e and "f3" in e:
            f3, lo, hi = e["f3"]
            for ax in (axg, axp):
                ax.axvspan(lo, hi, color=F3_COLOR, alpha=0.12, lw=0)
                ax.axvline(f3, color=F3_COLOR, lw=1)
            title += f"   ·   f−3dB ≈ {ins.fmt_si(f3, 'Hz', 4)} (95% {ins.fmt_si(lo, '', 4)}–{ins.fmt_si(hi, 'Hz', 4)})"
        if fit:
            title += f"   ·   GBW ≈ {ins.fmt_si(fit[0] * fit[1], 'Hz', 3)}"
        title += f"   ·   {len(rows)} points" + (f"   ·   {self.stage}" if self.running() else "")
        axg.set_title(title, fontsize=10)
        nxt = self.acq.get("next_hz") if (self.acq and self.running() and self.stage in ADAPTIVE_STAGES) else None
        if nxt:
            for ax in (axg, axp, axa):
                ax.axvline(nxt, color=NEXT_COLOR, ls=":", lw=1.6)
            axg.plot([], [], ":", color=NEXT_COLOR, lw=1.6, label=f"next: {ins.fmt_si(nxt, 'Hz', 4)}")
        axg.set_xscale("log")
        axg.set_xlim(f_lo, f_hi)
        axg.set_ylabel("Gain (dB)")
        if rows or e:
            ys = [r["gain_db"] for r in rows] + [r["gain_db"] for r in self.singles] + (list(e["mean"]) if e else [])
            lo_y, hi_y = min(ys), max(ys)
            span = max(hi_y - lo_y, 3.0)
            axg.set_ylim(lo_y - 0.12 * span, hi_y + 0.12 * span)
        else:
            axg.text(0.5, 0.5, "Run sweep: points, the GP estimate and the next frequency appear here as they come",
                     transform=axg.transAxes, ha="center", va="center", color=sg.MUTED)
        if rows or e:
            axg.legend(loc="lower left", fontsize=8, ncol=3)
        axp.set_ylabel("Phase (deg)")
        axp.axhline(-45, color="#999999", lw=0.8, ls="--")

        # ── acquisition
        a = self.acq
        if a is not None and "score" in a:
            fu = 10 ** a["u"]
            axa.plot(fu, a["sigma_n"], color=GP_COLOR, lw=1.2, ls="--", label="σn / max σn")
            if a["wc"] > 0:
                axa.plot(fu, a["c_w"], color="#2ca02c", lw=1.2, ls="--",
                         label="λ·|dμ/du| / max" + ("  (multiplies σ)" if a.get("form") == "gated" else ""))
            if a["wt"] > 0:
                lab = "λ·closeness to −3 dB" if a["mode"] == "target" else "γ·near −3 dB"
                axa.plot(fu, a["t_w"], color=F3_COLOR, lw=1.2, ls="--", label=lab)
            axa.plot(fu, a["score"], color="k", lw=1.6, label="score")
            blocked = np.where(a["blocked"], a["score"], np.nan)
            axa.plot(fu, blocked, color="#bbbbbb", lw=4, solid_capstyle="butt", label="too close to a point")
            i = int(np.argmin(np.abs(fu - a["next_hz"])))
            axa.plot(fu[i], a["score"][i], "o", color=NEXT_COLOR, ms=7)
            axa.legend(loc="upper left", fontsize=7, ncol=4)
        else:
            msg = {"ax": "Ax / BoTorch picks the next frequency (no score curve to show)"}.get(
                cfg.refiner, "The acquisition score appears in stage 4")
            if self.bracket:
                msg += f"  ·  search range {ins.fmt_si(self.bracket[0], '', 4)}–{ins.fmt_si(self.bracket[1], 'Hz', 4)}"
            axa.text(0.5, 0.5, msg, transform=axa.transAxes, ha="center", va="center", color=sg.MUTED, fontsize=9)
        if self.bracket:
            axa.axvspan(*self.bracket, color="#f2e6c9", alpha=0.6, lw=0, zorder=0)
        lgw = f",   λ = {cfg.lam:g},  γ = {cfg.gamma:g},  w = {cfg.target_width_db:g} dB"
        if cfg.refiner == "two_phase":
            mode = a.get("mode") if a else None
            head = {"explore": f"4a explore, {cfg.explore_n} points:  argmax [ {be.phase_text(cfg, 'explore')} ]"
                               f",   λ = {cfg.lam:g}   (GP refit after every point)",
                    "focus": f"4b −3 dB focus, {cfg.focus_n} points:  argmax [ {be.PHASE_TEXT['focus']} ]"
                             f",   γ = {cfg.gamma:g},  w = {cfg.target_width_db:g} dB"}.get(
                mode, f"two-phase: {cfg.explore_n} explore points ({FORM_TEXT[cfg.explore_form]}), then "
                      f"{cfg.focus_n} around −3 dB (σ + γ·near −3 dB){lgw}")
        else:
            head = FORMULA[cfg.refiner] + {"poster": lgw, "target": f",   λ = {cfg.lam:g}", "ax": ""}[cfg.refiner]
        axa.set_title(head, fontsize=8, loc="left", color="#444444", pad=3)
        axa.set_ylabel("acquisition")
        axa.set_xlabel("Frequency (Hz)")
        for ax in (axg, axp, axa):
            ax.grid(True, which="both", alpha=0.25)
            ax.tick_params(labelsize=8)
        for ax in (axg, axp):
            for lab in ax.get_xticklabels():
                lab.set_visible(False)
        self.canvas.draw_idle()

    def _draw_dc(self):
        ax, d = self.ax_dc, self.dc_rows
        ax.clear()
        if d is not None and len(d):
            dx, dy = d[:, 0] * 1e3, d[:, 1]
            ax.plot(dx, dy, "o-", color="#2ca02c", ms=3, lw=1)
            lin = (dy > 0.5) & (dy < 4.5)
            ttl = "DC transfer"
            if lin.sum() >= 2:
                k, b0 = np.polyfit(dx[lin] / 1e3, dy[lin], 1)
                ax.plot(dx[lin], k * dx[lin] / 1e3 + b0, "k:", lw=1.2)
                ttl += f": slope {k:.1f} V/V"
            ax.set_title(f"{ttl},  OUT {dy.min():.2f}–{dy.max():.2f} V", fontsize=10)
        ax.set_xlabel("IN+ − bias (mV)")
        ax.set_ylabel("OUT (V)")
        ax.grid(True, alpha=0.3)
        self.canvas_dc.draw_idle()

    # ════════════════════════════════════════════════════════════
    def show(self):
        self.win.deiconify()
        self.win.lift()

    def hide(self):
        self.win.withdraw()                       # a running sweep keeps going

    def shutdown(self):
        if self.running():
            self.engine.stop()
            self.engine.join(timeout=5.0)
