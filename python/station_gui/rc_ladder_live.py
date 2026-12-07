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
"""RC ladder live demo, built on the station GUI.

    python rc_ladder_live.py

Circuit:

    DAC 1_1 --R1--+--R2--+--R4-- DAC 1_3
                  A      B
                 C_A    C_B || R3
                  |      |
                 GND    GND

    ADS131A04 chip 1:  CH1 = DAC 1_1,  CH2 = node A,  CH3 = node B,  CH4 = DAC 1_3
    (AINxN of each channel to GND)

The full control GUI opens with the ladder already set up (two DAC blocks, four
ADS channels ticked and named), plus an "RC ladder" tab with:
  * the circuit with live node voltages
  * ADC setup: chip OSR and sample rate, with the noise of each channel
  * component values -> time constants and DC gains
  * a dotted model overlay: node A/B predicted from the *measured* DAC voltages
    (CH1/CH4 come from the same ADS frame as the nodes, so there is no timing offset)
  * "Run step sequence" (the 4-step demo) and "Fit" (R2, R3, R4, C_A, C_B from the data)

Everything else stays live: move the DAC sliders, switch a DAC to a waveform,
change OSR or the sample rate, and watch the nodes and the model follow.
"""

import math
import os
import sys
import threading

HERE = os.path.dirname(os.path.abspath(__file__))
sys.path.insert(0, HERE)

# ── board wiring and parts (edit here) ──────────────────────────
DAC1 = (1, 1)                    # (chip, channel) driving R1
DAC2 = (1, 3)                    # (chip, channel) driving R4
ADC_CHIP = 1
ADC_CH = {"V1": 1, "A": 2, "B": 3, "V2": 4}
NOMINAL = {"R1": 100e3, "R2": 100e3, "R3": 200e3, "R4": 200e3, "C_A": 10e-6, "C_B": 10e-6}
SEQUENCE = [(2.0, 0.0), (2.0, 2.0), (3.0, 1.0), (0.0, 0.0)]     # (DAC1 V, DAC2 V) per step
PRE_ROLL_S = 1.0
SETTINGS = os.path.join(HERE, "rc_ladder_live_settings.json")


def ads_key(name):
    return f"ADS C{ADC_CHIP}CH{ADC_CH[name]}"


# ════════════════════════════════════════════════════════════════
# Circuit model (pure numpy)
# ════════════════════════════════════════════════════════════════

def state_matrices(p):
    import numpy as np
    r1, r2, r3, r4, ca, cb = (p[k] for k in ("R1", "R2", "R3", "R4", "C_A", "C_B"))
    a = np.array([[-(1 / r1 + 1 / r2) / ca, 1 / (r2 * ca)],
                  [1 / (r2 * cb), -(1 / r2 + 1 / r3 + 1 / r4) / cb]])
    b = np.array([[1 / (r1 * ca), 0.0], [0.0, 1 / (r4 * cb)]])
    return a, b


def time_constants(p):
    import numpy as np
    lam = np.linalg.eigvals(state_matrices(p)[0]).real
    return sorted(-1 / lam, reverse=True)


def dc_gains(p):
    import numpy as np
    a, b = state_matrices(p)
    return -np.linalg.solve(a, b)          # [[A/V1, A/V2], [B/V1, B/V2]]


def simulate(t, u1, u2, x0, p):
    """Node A/B for inputs held constant between samples (zero-order hold).
    Exact per-step solution in modal coordinates, so uneven sample spacing is fine."""
    import numpy as np
    a, b = state_matrices(p)
    lam, vec = np.linalg.eig(a)
    lam, vec = lam.real, vec.real
    vinv = np.linalg.inv(vec)
    dt = np.diff(t)
    e = np.exp(np.outer(dt, lam))                          # (n-1, 2)
    g = (e - 1.0) / lam                                     # input gain per mode
    w = (vinv @ b @ np.vstack([u1[:-1], u2[:-1]])).T       # modal input, (n-1, 2)
    drive = g * w                                           # input term per step and mode
    z = np.empty((len(t), 2))
    z[0] = vinv @ np.asarray(x0, float)
    for mode in (0, 1):                                     # z[k+1] = e[k] z[k] + drive[k]
        zk, ek, dk = z[0, mode], e[:, mode].tolist(), drive[:, mode].tolist()
        col = [zk]
        for k in range(len(ek)):
            zk = ek[k] * zk + dk[k]
            col.append(zk)
        z[:, mode] = col
    x = z @ vec.T
    return x[:, 0], x[:, 1]


def step_inputs(t, set1, set2):
    """Put the DAC edges on the time grid.

    set1/set2 are the commanded-value traces (t, v) the GUI records for each
    DAC write, with both the old and new value at the write time. Returns a
    finer grid (ADS sample times + every DAC edge), the two inputs on it
    (constant until the next point), and where the ADS samples sit in the grid.
    """
    import numpy as np
    edges = [ts[1:][np.diff(vs) != 0] for ts, vs in (set1, set2)]
    grid = np.unique(np.concatenate([t] + [e[(e > t[0]) & (e < t[-1])] for e in edges]))

    def held(ts, vs):
        i = np.searchsorted(ts, grid, side="right") - 1
        return vs[np.clip(i, 0, len(vs) - 1)]

    return grid, held(*set1), held(*set2), np.searchsorted(grid, t)


def simulate_on(t, inputs, x0, p):
    """inputs = (v1, v2) sampled at t, or ('steps', grid, u1, u2, idx) from step_inputs()."""
    if isinstance(inputs[0], str):
        _, grid, u1, u2, idx = inputs
        ma, mb = simulate(grid, u1, u2, x0, p)
        return ma[idx], mb[idx]
    return simulate(t, inputs[0], inputs[1], x0, p)


FIT_NAMES = ("R2", "R3", "R4", "C_A", "C_B")


def fit_components(t, inputs, a, b, start):
    """Least-squares fit of R2, R3, R4, C_A, C_B (R1 fixed) to the node data."""
    import numpy as np
    from scipy.optimize import least_squares
    x0 = (a[0], b[0])

    def model(q):
        p = dict(start, **{k: math.exp(v) for k, v in zip(FIT_NAMES, q)})
        ma, mb = simulate_on(t, inputs, x0, p)
        return np.concatenate([ma - a, mb - b])

    q0 = np.log([start[k] for k in FIT_NAMES])
    sol = least_squares(model, q0, bounds=(q0 - 3.0, q0 + 3.0), x_scale=1.0)
    fitted = dict(start, **{k: math.exp(v) for k, v in zip(FIT_NAMES, sol.x)})
    rms = float(np.sqrt(np.mean(sol.fun ** 2)))
    return fitted, rms


# ════════════════════════════════════════════════════════════════
# RC ladder tab
# ════════════════════════════════════════════════════════════════

class LadderTab:
    def __init__(self, app):
        import tkinter as tk
        from tkinter import ttk
        import station_gui as sg
        self.app, self.tk, self.sg = app, tk, sg
        self.root = app.root
        self.params = dict(NOMINAL)
        self.fit_busy = False
        self.seq_jobs = []
        self.fit_note = tk.StringVar(value="")

        # preset: two DAC blocks, four ADS channels named
        b1 = app.add_stimulus_block("dac", *DAC1)
        b2 = app.add_stimulus_block("dac", *DAC2)
        for blk, name in ((b1, "V1"), (b2, "V2")):
            if blk is not None and not blk.alias.get():
                blk.alias.set(name)
        for name, label in (("V1", "V1 meas"), ("A", "node A"), ("B", "node B"), ("V2", "V2 meas")):
            alias = app.acq.vars[ads_key(name)][1].get() or label
            app.acq.select(ads_key(name), True, alias)

        outer = ttk.Frame(app.notebook)
        app.notebook.insert(0, outer, text="RC ladder")
        app.notebook.select(0)
        sf = sg.ScrollFrame(outer)
        sf.pack(fill="both", expand=True)
        tab = ttk.Frame(sf.interior, padding=6)
        tab.pack(fill="both", expand=True)

        # circuit drawing
        self.cv = tk.Canvas(tab, width=410, height=190, background=sg.PANEL, highlightthickness=0)
        self.cv.grid(row=0, column=0, sticky="nw")
        self._draw_circuit()

        # ADC setup
        adc = ttk.LabelFrame(tab, text=f" ADC  (ADS131A04 chip {ADC_CHIP}) ", padding=(8, 2, 8, 6))
        adc.grid(row=0, column=1, sticky="nsew", padx=6)
        top = ttk.Frame(adc)
        top.grid(row=0, column=0, columnspan=3, sticky="w")
        ttk.Label(top, text="OSR").pack(side="left")
        osr = ttk.Combobox(top, textvariable=app.acq.osr[ADC_CHIP], width=5, state="readonly",
                           values=[str(o) for o in sg.ADS_OSR_CHOICES])
        osr.pack(side="left", padx=(4, 10))
        osr.bind("<<ComboboxSelected>>", lambda e: app.acq._osr_changed(ADC_CHIP))
        ttk.Label(top, text="Rate (Hz)").pack(side="left")
        rate = ttk.Spinbox(top, textvariable=app.rate_var, values=(1, 2, 5, 10, 20, 30, 50), width=4,
                           command=app._rate_changed)
        rate.pack(side="left", padx=4)
        rate.bind("<Return>", lambda e: app._rate_changed())
        for j, h in enumerate(("channel", "mean", "noise, 2 s")):
            ttk.Label(adc, text=h, style="Hint.TLabel").grid(row=1, column=j, sticky="w", pady=(6, 0))
        self.noise = {}
        for i, name in enumerate(("V1", "A", "B", "V2"), start=2):
            ttk.Label(adc, text=f"CH{ADC_CH[name]} {name}").grid(row=i, column=0, sticky="w", padx=(0, 6))
            m, s = tk.StringVar(value="--"), tk.StringVar(value="--")
            ttk.Label(adc, textvariable=m, style="Value.TLabel", width=9).grid(row=i, column=1, sticky="w")
            ttk.Label(adc, textvariable=s, style="Value.TLabel", width=9).grid(row=i, column=2, sticky="w")
            self.noise[name] = (m, s)
        ttk.Label(adc, style="Hint.TLabel", wraplength=215, justify="left", text=(
            "Higher OSR = lower noise: compare 4096 and 128 once settled.")).grid(
            row=6, column=0, columnspan=3, sticky="w", pady=(4, 0))

        # components and model
        comp = ttk.LabelFrame(tab, text=" Components / model ", padding=(8, 2, 8, 6))
        comp.grid(row=0, column=2, sticky="nsew")
        self.entries = {}
        for i, (k, unit, scale) in enumerate((("R1", "kΩ", 1e3), ("R2", "kΩ", 1e3), ("R3", "kΩ", 1e3),
                                              ("R4", "kΩ", 1e3), ("C_A", "µF", 1e-6), ("C_B", "µF", 1e-6))):
            r, c = divmod(i, 2)
            ttk.Label(comp, text=f"{k} {unit}").grid(row=r, column=2 * c, sticky="w", padx=(0, 3))
            var = tk.StringVar(value=f"{NOMINAL[k] / scale:g}")
            e = ttk.Entry(comp, textvariable=var, width=6)
            e.grid(row=r, column=2 * c + 1, sticky="w", padx=(0, 8), pady=1)
            e.bind("<Return>", lambda ev: self._params_changed())
            self.entries[k] = (var, scale)
        self.show_model = tk.BooleanVar(value=True)
        ttk.Checkbutton(comp, text="Show model", variable=self.show_model,
                        command=self._model_toggled).grid(row=3, column=0, columnspan=2, sticky="w", pady=(4, 0))
        btns = ttk.Frame(comp)
        btns.grid(row=3, column=2, columnspan=2, sticky="e", pady=(4, 0))
        ttk.Button(btns, text="Nominal", width=7, style="Small.TButton", command=self._nominal).pack(side="left")
        ttk.Button(btns, text="Apply", width=6, style="Small.TButton",
                   command=self._params_changed).pack(side="left", padx=(4, 0))
        self.derived = tk.StringVar()
        ttk.Label(comp, textvariable=self.derived, style="Value.TLabel", justify="left").grid(
            row=4, column=0, columnspan=4, sticky="w", pady=(6, 0))

        # actions
        act = ttk.Frame(tab)
        act.grid(row=1, column=0, columnspan=3, sticky="w", pady=(8, 0))
        self.seq_btn = ttk.Button(act, text="▶  Run step sequence", style="Accent.TButton", command=self.run_sequence)
        self.seq_btn.pack(side="left")
        self.fit_btn = ttk.Button(act, text="Fit components to data", command=self.fit)
        self.fit_btn.pack(side="left", padx=8)
        self.auto_fit = tk.BooleanVar(value=True)
        ttk.Checkbutton(act, text="Fit when the sequence ends", variable=self.auto_fit).pack(side="left")
        ttk.Label(tab, textvariable=self.fit_note, style="Hint.TLabel", wraplength=900, justify="left").grid(
            row=2, column=0, columnspan=3, sticky="nw", pady=(6, 0))
        self.fit_note.set("1) Connect STM32.  2) Run step sequence, or press Start and move the V1 / V2 "
                          "sliders.  The dotted lines are the model driven by the measured V1 and V2.")
        self._params_changed(log=False)
        self.root.after(1000, self._tick)

    # ── drawing ─────────────────────────────────────────────────
    def _zig_h(self, x0, x1, y, label):
        n, h = 6, 7
        pts = [x0, y]
        step = (x1 - x0) / (n + 1)
        for i in range(n):
            pts += [x0 + step * (i + 1), y + (h if i % 2 == 0 else -h)]
        pts += [x1, y]
        self.cv.create_line(*pts, width=2, fill="#334555")
        self.labels[label] = self.cv.create_text((x0 + x1) / 2, y - 16, text=label, font=(self.sg.FONT, 8),
                                                 fill="#334555")

    def _zig_v(self, x, y0, y1, label):
        n, h = 6, 7
        pts = [x, y0]
        step = (y1 - y0) / (n + 1)
        for i in range(n):
            pts += [x + (h if i % 2 == 0 else -h), y0 + step * (i + 1)]
        pts += [x, y1]
        self.cv.create_line(*pts, width=2, fill="#334555")
        self.labels[label] = self.cv.create_text(x + 14, (y0 + y1) / 2, text=label, anchor="w",
                                                 font=(self.sg.FONT, 8), fill="#334555")

    def _cap(self, x, y0, y1, label):
        ym = (y0 + y1) / 2
        self.cv.create_line(x, y0, x, ym - 4, width=2, fill="#334555")
        self.cv.create_line(x - 12, ym - 4, x + 12, ym - 4, width=3, fill="#334555")
        self.cv.create_line(x - 12, ym + 4, x + 12, ym + 4, width=3, fill="#334555")
        self.cv.create_line(x, ym + 4, x, y1, width=2, fill="#334555")
        self.labels[label] = self.cv.create_text(x - 16, ym, text=label, anchor="e", font=(self.sg.FONT, 8),
                                                 fill="#334555")

    def _gnd(self, x, y):
        for i, w in enumerate((12, 8, 4)):
            self.cv.create_line(x - w, y + 4 * i, x + w, y + 4 * i, width=2, fill="#334555")

    def _draw_circuit(self):
        cv, sg = self.cv, self.sg
        self.labels = {}
        y = 60
        xs1, xa, xb, xs2 = 28, 142, 272, 380
        cv.create_line(xs1, y, 50, y, width=2, fill="#334555")
        self._zig_h(50, 112, y, "R1")
        cv.create_line(112, y, 172, y, width=2, fill="#334555")
        self._zig_h(172, 238, y, "R2")
        cv.create_line(238, y, 302, y, width=2, fill="#334555")
        self._zig_h(302, 360, y, "R4")
        cv.create_line(360, y, xs2, y, width=2, fill="#334555")
        for x in (xs1, xs2):
            cv.create_oval(x - 6, y - 6, x + 6, y + 6, width=2, outline=sg.ACCENT, fill=sg.PANEL)
        for x in (xa, xb):
            cv.create_oval(x - 4, y - 4, x + 4, y + 4, fill="#1c2a37")
        cv.create_text(xa, y - 28, text="A", font=(sg.FONT, 10, "bold"))
        cv.create_text(xb, y - 28, text="B", font=(sg.FONT, 10, "bold"))
        self._cap(xa, y, 150, "C_A")
        self._gnd(xa, 150)
        cv.create_line(xb, y, xb, 85, width=2, fill="#334555")
        cv.create_line(xb - 22, 85, xb + 22, 85, width=2, fill="#334555")
        self._cap(xb - 22, 85, 140, "C_B")
        self._zig_v(xb + 22, 85, 140, "R3")
        cv.create_line(xb - 22, 140, xb + 22, 140, width=2, fill="#334555")
        cv.create_line(xb, 140, xb, 150, width=2, fill="#334555")
        self._gnd(xb, 150)
        k1, k2 = f"DAC {DAC1[0]}_{DAC1[1]}", f"DAC {DAC2[0]}_{DAC2[1]}"
        cv.create_text(xs1, y + 22, text=f"{k1}\nCH{ADC_CH['V1']}", font=(sg.FONT, 8), justify="center")
        cv.create_text(xs2, y + 22, text=f"{k2}\nCH{ADC_CH['V2']}", font=(sg.FONT, 8), justify="center")
        cv.create_text(xa + 26, y + 14, text=f"CH{ADC_CH['A']}", font=(sg.FONT, 8), fill=sg.MUTED)
        cv.create_text(xb - 40, y + 14, text=f"CH{ADC_CH['B']}", font=(sg.FONT, 8), fill=sg.MUTED)
        self.live = {
            "V1": cv.create_text(xs1 + 8, 18, text="--", font=("Consolas", 10, "bold"), fill=sg.ACCENT),
            "A": cv.create_text(xa, 12, text="--", font=("Consolas", 10, "bold"), fill=sg.ACCENT),
            "B": cv.create_text(xb, 12, text="--", font=("Consolas", 10, "bold"), fill=sg.ACCENT),
            "V2": cv.create_text(xs2 - 8, 18, text="--", font=("Consolas", 10, "bold"), fill=sg.ACCENT),
        }
        cv.create_text(6, 182, anchor="w", font=(sg.FONT, 8), fill=sg.MUTED,
                       text="Live values: ADS131A04 (mean of the last 0.25 s)")

    # ── parameters ──────────────────────────────────────────────
    def _read_entries(self):
        out = {}
        for k, (var, scale) in self.entries.items():
            v = float(var.get()) * scale
            if v <= 0:
                raise ValueError(k)
            out[k] = v
        return out

    def _set_entries(self, p):
        for k, (var, scale) in self.entries.items():
            var.set(f"{p[k] / scale:.4g}")

    def _nominal(self):
        self._set_entries(NOMINAL)
        self._params_changed()

    def _params_changed(self, log=True):
        try:
            self.params = self._read_entries()
        except ValueError as exc:
            self.fit_note.set(f"⚠ {exc}: enter a positive number")
            return
        taus = time_constants(self.params)
        g = dc_gains(self.params)
        self.derived.set(f"τ {taus[0]:.3f} s, {taus[1]:.3f} s\n"
                         f"settle 0.1%: {self.hold_time():.1f} s\n"
                         f"A = {g[0, 0]:.3f} V1 + {g[0, 1]:.3f} V2\n"
                         f"B = {g[1, 0]:.3f} V1 + {g[1, 1]:.3f} V2")
        for k in ("R1", "R2", "R3", "R4", "C_A", "C_B"):
            unit, scale = ("kΩ", 1e3) if k.startswith("R") else ("µF", 1e-6)
            self.cv.itemconfigure(self.labels[k], text=f"{k} {self.params[k] / scale:.4g} {unit}")
        if log:
            self.app.log("RC model: " + ", ".join(f"{k}={self.entries[k][0].get()}" for k in self.entries))

    def hold_time(self):
        return round(max(time_constants(self.params)) * math.log(1000) * 1.15, 1)

    def _model_toggled(self):
        if not self.show_model.get():
            self.app.remove_overlay("model A")
            self.app.remove_overlay("model B")

    # ── data ────────────────────────────────────────────────────
    def _series(self, t_from=None):
        """(t, inputs, A, B) for the model.

        Inputs are the DAC edges at their write times (the GUI records every
        commanded value), which matches the data to ~1-2 mV. If those traces are
        missing it falls back to the DAC voltages measured on CH1/CH4, which only
        place each edge to within one sample period.
        """
        import numpy as np
        bufs = [self.app.store.get(ads_key(n)) for n in ("V1", "A", "B", "V2")]
        if any(b is None or b.n < 3 for b in bufs[1:3]):
            return None
        n = min(b.n for b in bufs[1:3])
        t, a, b = bufs[1].t[:n], bufs[1].v[:n], bufs[2].v[:n]
        i0 = 0 if t_from is None else max(np.searchsorted(t, t_from) - 1, 0)
        t, a, b = t[i0:], a[i0:], b[i0:]
        if len(t) < 3:
            return None
        sets = [self.app.store.get(f"DAC {c}_{ch}{self.sg.SET_SUFFIX}") for c, ch in (DAC1, DAC2)]
        if all(x is not None and x.n > 1 and x.t[0] <= t[-1] for x in sets):
            inputs = ("steps",) + step_inputs(t, sets[0].data(), sets[1].data())
        elif bufs[0] is not None and bufs[3] is not None and min(bufs[0].n, bufs[3].n) >= i0 + len(t):
            inputs = (bufs[0].v[i0:i0 + len(t)], bufs[3].v[i0:i0 + len(t)])
        else:
            return None
        return t, inputs, a, b

    def _tick(self):
        import numpy as np
        try:
            for name, key in (("V1", ads_key("V1")), ("A", ads_key("A")), ("B", ads_key("B")),
                              ("V2", ads_key("V2"))):
                buf = self.app.store.get(key)
                m, s = self.noise[name]
                if buf is None or buf.n == 0:
                    self.cv.itemconfigure(self.live[name], text="--")
                    continue
                t, v = buf.data()
                last = v[np.searchsorted(t, t[-1] - 2.0):]
                mean = buf.recent_mean()
                self.cv.itemconfigure(self.live[name], text=f"{mean:.3f} V")
                m.set(f"{mean:+.4f} V")
                sd = float(np.std(last))
                s.set("settling" if sd > 10e-3 else f"{sd * 1e3:.2f} mV" if sd > 1e-3 else f"{sd * 1e6:.1f} µV")
                self.cv.itemconfigure(self.live[name], fill=self.app._color(key))
            if self.show_model.get():
                self._update_model()
        except Exception as exc:
            self.app.log(f"RC tab: {exc}", "error")
        self.root.after(1000, self._tick)

    def _update_model(self):
        window = None if self.app.show_all.get() else self.app._t_now() - float(self.app.window_var.get() or 30)
        data = self._series(window)
        if data is None:
            return
        t, inputs, a, b = data
        ma, mb = simulate_on(t, inputs, (a[0], b[0]), self.params)
        self.app.set_overlay("model A", "node A model", t, ma, color_key=ads_key("A"))
        self.app.set_overlay("model B", "node B model", t, mb, color_key=ads_key("B"))

    # ── step sequence ───────────────────────────────────────────
    def _set_dc(self, key, level):
        blk = self.app.blocks.get(key)
        if blk is None:
            return
        blk.mode.set("DC")
        blk._show_mode()
        blk.level.set(f"{level:.3f}")
        blk._apply()

    def run_sequence(self):
        from tkinter import messagebox
        ctrl = self.app.backend.dac_controller
        if not self.app.backend.connected("STM32" if ctrl == "STM32" else "NI"):
            messagebox.showinfo("RC ladder", f"Connect {ctrl} first (it drives the DAC80508 chain).")
            return
        if not self.app.backend.connected("STM32"):
            messagebox.showinfo("RC ladder", "Connect the STM32 too: it reads the ADS131A04.")
            return
        for job in self.seq_jobs:
            self.root.after_cancel(job)
        k1, k2 = f"DAC {DAC1[0]}_{DAC1[1]}", f"DAC {DAC2[0]}_{DAC2[1]}"
        self._set_dc(k1, 0.0)
        self._set_dc(k2, 0.0)
        self.app.clear()
        if not self.app.backend.acquiring.is_set():
            self.app.start()
        hold = self.hold_time()
        self.seq_btn.configure(state="disabled")
        self.fit_note.set(f"Sequence running: {len(SEQUENCE)} steps, {hold:.1f} s each "
                          f"(from the τ of the current component values).")
        self.seq_jobs = []
        for i, (va, vb) in enumerate(SEQUENCE):
            ms = int((PRE_ROLL_S + i * hold) * 1000)
            self.seq_jobs.append(self.root.after(ms, lambda va=va, vb=vb: (self._set_dc(k1, va), self._set_dc(k2, vb))))
        end = int((PRE_ROLL_S + len(SEQUENCE) * hold) * 1000)
        self.seq_jobs.append(self.root.after(end, self._sequence_done))

    def _sequence_done(self):
        self.seq_btn.configure(state="normal")
        self.fit_note.set("Sequence done.")
        if self.auto_fit.get():
            self.fit()

    # ── fit ─────────────────────────────────────────────────────
    def fit(self):
        if self.fit_busy:
            return
        data = self._series()
        if data is None or len(data[0]) < 50:
            self.fit_note.set("Not enough data to fit yet (need the four ADS channels recording).")
            return
        self.fit_busy = True
        self.fit_btn.configure(state="disabled")
        self.fit_note.set(f"Fitting {len(data[0])} samples…")
        start = dict(self.params)

        def work():
            try:
                fitted, rms = fit_components(*data, start)
                self.root.after(0, lambda: self._fit_done(fitted, rms, None))
            except Exception as exc:
                err = exc
                self.root.after(0, lambda: self._fit_done(None, None, err))

        threading.Thread(target=work, daemon=True).start()

    def _fit_done(self, fitted, rms, exc):
        self.fit_busy = False
        self.fit_btn.configure(state="normal")
        if exc is not None:
            self.fit_note.set(f"Fit failed: {exc}")
            return
        self._set_entries(fitted)
        self._params_changed(log=False)
        diffs = ", ".join(f"{k} {fitted[k] / NOMINAL[k] * 100 - 100:+.1f}%" for k in FIT_NAMES)
        self.fit_note.set(f"Fit (R1 fixed): residual {rms * 1e3:.2f} mV RMS.  vs nominal: {diffs}.  "
                          f"Press Nominal to go back.")
        self.app.log(f"RC fit: residual {rms * 1e3:.2f} mV; " + ", ".join(
            f"{k}={fitted[k] / (1e3 if k.startswith('R') else 1e-6):.4g}" for k in FIT_NAMES))


def main():
    import tkinter as tk
    import station_gui as sg
    root = tk.Tk()
    app = sg.StationApp(root, settings_file=SETTINGS, title="RC Ladder Live Demo")
    LadderTab(app)
    root.mainloop()


if __name__ == "__main__":
    main()
