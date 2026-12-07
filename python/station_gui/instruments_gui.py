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
"""External instruments window: auto-detect + control panels.

Opened from the "External instruments" button in the station GUI header. Every
recognised instrument gets its own tab and its own worker thread:

  Function generator  function / frequency / amplitude / offset / load per channel, output on/off
  Oscilloscope        run / stop / single / autoset, channels, timebase, trigger, acquisition,
                      four live measurements, waveform capture (plot + save)
  Multimeter          function / range / NPLC, single or continuous readings, statistics, trend
  Other (e.g. 2450)   SCPI console

DMM readings and scope voltage measurements can also be sent to the main
live plot (they are recorded while the main acquisition is running).
"""

import csv
import math
import os
import queue
import threading
import time
from datetime import datetime
import tkinter as tk
from tkinter import ttk, filedialog, messagebox

import numpy as np
from matplotlib.figure import Figure
from matplotlib.backends.backend_tkagg import FigureCanvasTkAgg, NavigationToolbar2Tk

import inst_link as ins

WAVE_POINTS = 10_000                     # points read per channel for the display (first part of the record)
import station_gui as sg

KIND_TAB = {"scope": "scope", "afg": "AFG", "dmm": "DMM", "smu": "SMU", "other": "console"}
SCOPE_COLORS = {1: "#c9a400", 2: "#00a3c4", 3: "#c2185b", 4: "#2e9b4f"}       # Tek CH1-CH4 hues
VDIV = ["1m", "2m", "5m", "10m", "20m", "50m", "100m", "200m", "500m", "1", "2", "5", "10"]
TDIV = ["1n", "2n", "4n", "10n", "20n", "40n", "100n", "200n", "400n", "1u", "2u", "4u", "10u", "20u", "40u",
        "100u", "200u", "400u", "1m", "2m", "4m", "10m", "20m", "40m", "100m", "200m", "400m", "1", "2", "4", "10"]


def si_text(v):
    """0.5 -> '500m', 2e-6 -> '2u' (for combobox values)."""
    s = ins.fmt_si(v, "", 3).replace(" ", "").replace("µ", "u")
    return s


# ════════════════════════════════════════════════════════════════
# Window
# ════════════════════════════════════════════════════════════════

class InstrumentsWindow:
    def __init__(self, app):
        self.app = app
        self.win = tk.Toplevel(app.root)
        self.win.title("External instruments")
        self.win.geometry("1280x840")
        self.win.configure(background=sg.BG)
        self.win.protocol("WM_DELETE_WINDOW", self.hide)
        self.events = queue.Queue()
        self.rm, self.backend_name = None, ""
        self.entries, self.workers, self.panels = {}, {}, {}
        self.extra = []
        self.scanning = False

        top = ttk.Frame(self.win, style="App.TFrame", padding=(12, 10, 12, 6))
        top.pack(fill="x")
        self.scan_btn = ttk.Button(top, text="Scan & connect", style="Accent.TButton", command=self.scan)
        self.scan_btn.pack(side="left")
        ttk.Button(top, text="Disconnect all", command=lambda: self.disconnect_all(False)).pack(side="left", padx=6)
        ttk.Label(top, text="Add address", style="App.TLabel").pack(side="left", padx=(16, 4))
        self.addr = tk.StringVar()
        e = ttk.Entry(top, textvariable=self.addr, width=34)
        e.pack(side="left")
        e.bind("<Return>", lambda ev: self._add_address())
        ttk.Button(top, text="Add + scan", command=self._add_address).pack(side="left", padx=4)
        self.status = tk.StringVar(value="Press Scan & connect.")
        ttk.Label(top, textvariable=self.status, style="Status.TLabel").pack(side="right")

        tree_frame = ttk.Frame(self.win, style="App.TFrame", padding=(12, 0, 12, 6))
        tree_frame.pack(fill="x")
        cols = ("instrument", "type", "status", "resource")
        self.tree = ttk.Treeview(tree_frame, columns=cols, show="headings", height=4)
        for c, w in zip(cols, (300, 130, 230, 420)):
            self.tree.heading(c, text=c.capitalize())
            self.tree.column(c, width=w, anchor="w")
        self.tree.pack(fill="x")
        self.tree.bind("<Double-1>", self._tree_double)
        ttk.Label(tree_frame, style="Status.TLabel", text=(
            "Serial (ASRL) ports are skipped, so the STM32 port is never touched. Double-click a "
            "listed instrument to connect or disconnect it. Instruments stay connected when this "
            "window is closed; Disconnect all releases them for other scripts.")).pack(anchor="w", pady=(4, 0))

        self.nb = ttk.Notebook(self.win)
        self.nb.pack(fill="both", expand=True, padx=12, pady=(0, 12))
        self.win.after(80, self._pump)

    # ── window ──────────────────────────────────────────────────
    def show(self):
        self.win.deiconify()
        self.win.lift()

    def hide(self):
        self.win.withdraw()

    def log(self, text, tag="gui"):
        self.app.log(text, tag)

    # ── scanning ────────────────────────────────────────────────
    def _add_address(self):
        a = self.addr.get().strip()
        if a and a not in self.extra:
            self.extra.append(a)
        self.scan()

    def scan(self):
        if self.scanning:
            return
        self.scanning = True
        self.scan_btn.configure(state="disabled")
        self.status.set("Scanning VISA resources…")

        def work():
            try:
                if self.rm is None:
                    self.rm, self.backend_name = ins.open_resource_manager()
                found = ins.scan(self.rm, extra=self.extra, skip=set(self.workers), log=self.log)
                self.events.put(("scan", found, None))
            except Exception as exc:
                self.events.put(("scan", None, exc))

        threading.Thread(target=work, daemon=True).start()

    def _on_scan(self, found, err):
        self.scanning = False
        self.scan_btn.configure(state="normal")
        if err is not None:
            self.status.set(f"VISA not available: {err}")
            self.log(f"[VISA] {err}", "error")
            if isinstance(err, ModuleNotFoundError) or "pyvisa is not installed" in str(err):
                messagebox.showerror("External instruments", "pyvisa is not installed.\n\npip install pyvisa pyvisa-py",
                                     parent=self.win)
            return
        new = 0
        for e in found:
            self.entries[e["resource"]] = e
            if e["handle"] is not None and e["kind"] in ("scope", "afg", "dmm"):
                self.connect(e)
                new += 1
            elif e["handle"] is not None:
                e["handle"].close()                   # leave SMUs etc. free for other scripts
                e["handle"] = None
            self._tree_update(e["resource"])
        n_conn = len(self.workers)
        self.status.set(f"{self.backend_name}: {len(self.entries)} found, {n_conn} connected"
                        + (f" ({new} new)" if new else ""))
        self._update_summary()

    def _tree_update(self, res):
        e = self.entries[res]
        if res in self.workers:
            status = "connected"
        elif e.get("error"):
            status = "not available (busy / no response)"
        else:
            status = "found, not connected"
        name = f"{e.get('maker', '').title()} {e.get('model', '?')}".strip() if e.get("idn") else "?"
        values = (name, ins.KIND_NAMES.get(e["kind"], "?"), status, res)
        if self.tree.exists(res):
            self.tree.item(res, values=values)
        else:
            self.tree.insert("", "end", iid=res, values=values)

    def _tree_double(self, _):
        sel = self.tree.selection()
        if not sel:
            return
        res = sel[0]
        if res in self.workers:
            if messagebox.askyesno("Disconnect", f"Disconnect {self.entries[res].get('model')}?", parent=self.win):
                self.disconnect(res)
            return
        e = self.entries[res]
        try:
            h = self.rm.open_resource(res, open_timeout=3000)
            h.write_termination = h.read_termination = "\n"
            e["handle"], e["error"] = h, None
            self.connect(e)
            self._tree_update(res)
            self._update_summary()
        except Exception as exc:
            messagebox.showerror("Connect", f"{res}\n{exc}", parent=self.win)

    # ── connections ─────────────────────────────────────────────
    def connect(self, entry):
        res = entry["resource"]
        drv = ins.make_driver(entry)
        worker = ins.InstrumentWorker(res, drv, self.events)
        cls = {"scope": ScopePanel, "afg": AFGPanel, "dmm": DMMPanel}.get(entry["kind"], ConsolePanel)
        panel = cls(self.nb, self, res, drv, worker)
        self.workers[res], self.panels[res] = worker, panel
        self.nb.add(panel, text=f" {entry['model']} · {KIND_TAB.get(entry['kind'], 'console')} ")
        self.nb.select(panel)
        worker.start()
        self.log(f"[VISA] connected {entry['model']} ({ins.KIND_NAMES.get(entry['kind'])}) at {res}")

    def disconnect(self, res, final=None):
        w = self.workers.get(res)
        if w is not None:
            self.panels[res].before_close()
            w.stop(final)

    def disconnect_all(self, outputs_off):
        for res, panel in list(self.panels.items()):
            final = panel.drv.all_off if outputs_off and isinstance(panel.drv, ins.FunctionGenerator) else None
            self.disconnect(res, final)

    def all_afg_off(self):
        for panel in self.panels.values():
            if isinstance(panel, AFGPanel):
                panel.all_off()

    def shutdown(self, outputs_off):
        self.disconnect_all(outputs_off)
        deadline = time.perf_counter() + 3.0
        for w in list(self.workers.values()):
            w.join(max(0.0, deadline - time.perf_counter()))
        if self.rm is not None:
            try:
                self.rm.close()
            except Exception:
                pass

    def _on_closed(self, res):
        panel = self.panels.pop(res, None)
        self.workers.pop(res, None)
        if panel is not None:
            panel.destroy()
        if res in self.entries:
            self.entries[res]["handle"] = None
            self._tree_update(res)
        self.log(f"[VISA] {self.entries.get(res, {}).get('model', res)} disconnected")
        self._update_summary()

    def _update_summary(self):
        names = [self.entries[r]["model"] for r in self.workers]
        self.app.ext_var.set("External: " + (" · ".join(names) if names else "none connected"))

    def _pump(self):
        try:
            for _ in range(500):
                ev = self.events.get_nowait()
                if ev[0] == "scan":
                    self._on_scan(ev[1], ev[2])
                else:
                    _, key, tag, res, err, t = ev
                    if tag == "closed":
                        self._on_closed(key)
                    elif key in self.panels:
                        self.panels[key].on_result(tag, res, err, t)
        except queue.Empty:
            pass
        self.win.after(80, self._pump)


# ════════════════════════════════════════════════════════════════
# Panels
# ════════════════════════════════════════════════════════════════

class Console(ttk.LabelFrame):
    def __init__(self, master, panel):
        super().__init__(master, text=" SCPI console ", padding=(8, 2, 8, 6))
        self.panel = panel
        row = ttk.Frame(self)
        row.pack(fill="x")
        self.cmd = tk.StringVar(value="*IDN?")
        e = ttk.Entry(row, textvariable=self.cmd, width=36)
        e.pack(side="left", fill="x", expand=True)
        e.bind("<Return>", lambda ev: self.send(query=self.cmd.get().strip().endswith("?")))
        ttk.Button(row, text="Write", command=lambda: self.send(False)).pack(side="left", padx=(4, 0))
        ttk.Button(row, text="Query", command=lambda: self.send(True)).pack(side="left", padx=4)
        self.out = tk.Text(self, height=4, font=("Consolas", 9), background="#101820", foreground="#d5e1e9",
                           relief="flat", wrap="word")
        self.out.pack(fill="x", pady=(4, 0))

    def send(self, query):
        cmd = self.cmd.get().strip()
        if not cmd:
            return
        drv = self.panel.drv
        if query:
            self.panel.call("console", lambda: f"{cmd} → {drv.query(cmd)}")
        else:
            self.panel.call("console", lambda: (drv.write(cmd), f"{cmd} → written")[1])

    def show(self, text, err):
        self.out.insert("end", (f"⚠ {err}" if err else text) + "\n")
        self.out.see("end")


class InstPanel(ttk.Frame):
    def __init__(self, master, owner, key, drv, worker):
        super().__init__(master, padding=8)
        self.owner, self.key, self.drv, self.w = owner, key, drv, worker
        self.app = owner.app
        self.msg = tk.StringVar(value="Connecting…")
        head = ttk.Frame(self)
        head.pack(fill="x")
        ttk.Label(head, text=drv.info.get("idn", ""), style="Field.TLabel").pack(side="left")
        ttk.Button(head, text="Disconnect", command=lambda: owner.disconnect(key)).pack(side="right")
        ttk.Label(self, textvariable=self.msg, style="Hint.TLabel").pack(anchor="w", pady=(2, 6))
        self.body = ttk.Frame(self)
        self.body.pack(fill="both", expand=True)

    def call(self, tag, fn, *args):
        self.w.submit(tag, fn, *args)

    def on_result(self, tag, res, err, t):
        if tag == "setup":
            if err:
                self.msg.set(f"⚠ {err}")
                self.owner.log(f"[VISA] {self.drv.model}: {err}", "error")
            else:
                self.msg.set("Connected.")
                self.after_setup()
        elif tag == "console":
            self.console.show(res, err)
        else:
            self.handle(tag, res, err, t)

    def after_setup(self):
        pass

    def handle(self, tag, res, err, t):
        if err:
            self.msg.set(f"⚠ {tag}: {err}")

    def before_close(self):
        pass

    def emit(self, key, t, value):
        """Send a value to the main live plot while the main acquisition runs."""
        if key in self.app.external and self.app.backend.acquiring.is_set() and value is not None:
            self.app.backend.emit_point(key, t, value)


class ConsolePanel(InstPanel):
    def __init__(self, *a):
        super().__init__(*a)
        ttk.Label(self.body, style="Hint.TLabel", wraplength=700, justify="left", text=(
            "No control panel for this instrument type yet. Use the SCPI console below "
            "(commands are sent as typed).")).pack(anchor="w", pady=(0, 8))
        self.console = Console(self.body, self)
        self.console.pack(fill="x")


# ── function generator ─────────────────────────────────────────
class AFGPanel(InstPanel):
    def __init__(self, *a):
        super().__init__(*a)
        self.ch = {}
        for ch in range(1, self.drv.channels + 1):
            self.ch[ch] = self._channel_frame(ch)
        ttk.Label(self.body, style="Hint.TLabel", wraplength=900, justify="left", text=(
            "Load = what the AFG assumes it drives: High Z for a scope or DUT input, 50 Ω only with a 50 Ω "
            "termination (into high Z the real voltage is then twice the setting). Amplitude and offset limits depend "
            "on the model and are halved into 50 Ω. Apply does not change the output on/off state.")).pack(
            anchor="w", pady=(6, 8))
        self.console = Console(self.body, self)
        self.console.pack(fill="x")

    def _channel_frame(self, ch):
        lf = ttk.LabelFrame(self.body, text=f" Channel {ch} ", padding=(10, 4, 10, 8))
        lf.pack(fill="x", pady=(0, 8))
        v = {k: tk.StringVar() for k in ("shape", "freq", "period", "vpp", "offset", "load", "sym", "duty")}
        v["shape"].set("Sine")
        v["load"].set("High Z")
        sg.link_reciprocal(v["freq"], v["period"], parse=ins.parse_si)
        grid = [("Function", "shape"), ("Frequency (Hz)", "freq"), ("Period (s)", "period"), ("Amplitude (Vpp)", "vpp"),
                ("Offset (V)", "offset"), ("Load", "load"), ("Ramp symmetry (%)", "sym"), ("Pulse duty (%)", "duty")]
        w = {}
        for i, (label, key) in enumerate(grid):
            lab = ttk.Label(lf, text=label)
            lab.grid(row=0, column=i, sticky="w", padx=(0, 10))
            if key == "shape":
                wid = ttk.Combobox(lf, textvariable=v[key], values=list(self.drv.SHAPES), width=9, state="readonly")
                wid.bind("<<ComboboxSelected>>", lambda e, c=ch: self._shape_changed(c))
            elif key == "load":
                wid = ttk.Combobox(lf, textvariable=v[key], values=("High Z", "50"), width=8)
            else:
                wid = ttk.Entry(lf, textvariable=v[key], width=11)
                wid.bind("<Return>", lambda e, c=ch: self.apply(c))
            wid.grid(row=1, column=i, sticky="w", padx=(0, 10))
            w[key] = (lab, wid)
        btns = ttk.Frame(lf)
        btns.grid(row=2, column=0, columnspan=8, sticky="w", pady=(8, 0))
        ttk.Button(btns, text="Apply", style="Accent.TButton", command=lambda c=ch: self.apply(c)).pack(side="left")
        ttk.Button(btns, text="Read back", command=lambda c=ch: self.call(f"state{c}", self.drv.state, c)).pack(
            side="left", padx=6)
        out = tk.Button(btns, text="Output OFF", width=14, relief="flat", font=(sg.FONT, 10, "bold"),
                        bg="#9aa7b2", fg="white", activebackground="#7d8a95",
                        command=lambda c=ch: self.toggle(c))
        out.pack(side="left", padx=(20, 0))
        note = tk.StringVar()
        ttk.Label(lf, textvariable=note, style="Hint.TLabel").grid(row=3, column=0, columnspan=8, sticky="w", pady=(4, 0))
        return dict(vars=v, widgets=w, out=out, on=False, note=note, keep_note=False)

    def _shape_changed(self, ch):
        c = self.ch[ch]
        shape = c["vars"]["shape"].get()
        periodic = shape not in ("DC", "Noise")
        states = {"freq": periodic, "period": periodic, "vpp": shape != "DC", "sym": shape == "Ramp",
                  "duty": shape == "Pulse"}
        for key, on in states.items():
            c["widgets"][key][1].configure(state="normal" if on else "disabled")
        c["widgets"]["offset"][0].configure(text="DC level (V)" if shape == "DC" else "Offset (V)")

    def after_setup(self):
        for ch in self.ch:
            self.call(f"state{ch}", self.drv.state, ch)

    def apply(self, ch):
        v = self.ch[ch]["vars"]
        try:
            shape = v["shape"].get()
            load_txt = v["load"].get().strip()
            load = math.inf if load_txt.upper().replace(" ", "") in ("HIGHZ", "INF", "") else ins.parse_si(load_txt)
            args = (ch, shape, ins.parse_si(v["freq"].get() or "1k"), ins.parse_si(v["vpp"].get() or "1"),
                    ins.parse_si(v["offset"].get() or "0"), load, float(v["sym"].get() or 50),
                    float(v["duty"].get() or 50))
        except ValueError as exc:
            self.ch[ch]["note"].set(f"⚠ {exc}")
            return
        self.ch[ch]["note"].set("Applying…")
        self.call(f"apply{ch}", self.drv.apply, *args)

    def toggle(self, ch):
        self.call(f"out{ch}", lambda c=ch, on=not self.ch[ch]["on"]: self.drv.output(on, c))

    def all_off(self):
        for ch in self.ch:
            self.call(f"out{ch}", lambda c=ch: self.drv.output(False, c))

    def _show_output(self, ch, on):
        c = self.ch[ch]
        c["on"] = on
        c["out"].configure(text="Output ON" if on else "Output OFF", bg="#2e9b6f" if on else "#9aa7b2",
                           activebackground="#24805b" if on else "#7d8a95")

    def handle(self, tag, res, err, t):
        ch = int(tag[-1]) if tag[-1].isdigit() else None
        if tag.startswith("state") and ch:
            if err:
                self.ch[ch]["note"].set(f"⚠ read back: {err}")
                return
            v = self.ch[ch]["vars"]
            v["shape"].set(res["shape"])
            v["freq"].set(f"{res['freq']:.10g}")
            v["vpp"].set(f"{res['vpp']:.6g}")
            v["offset"].set(f"{res['offset']:.6g}")
            v["load"].set("High Z" if math.isinf(res["load"]) else f"{res['load']:g}")
            v["sym"].set(f"{res['symmetry']:g}")
            v["duty"].set(f"{res['duty']:g}")
            self._shape_changed(ch)
            self._show_output(ch, res["output"])
            if self.ch[ch]["keep_note"]:               # keep the error from the last Apply visible
                self.ch[ch]["keep_note"] = False
            else:
                self.ch[ch]["note"].set("Read back from the instrument.")
        elif tag.startswith("apply") and ch:
            if err:
                self.ch[ch]["note"].set(f"⚠ {err}  (fields show what the instrument has now)")
                self.ch[ch]["keep_note"] = True
                self.owner.log(f"[{self.drv.model}] CH{ch}: {err}", "error")
            else:
                self.ch[ch]["note"].set("Applied.")
                self.owner.log(f"[{self.drv.model}] CH{ch}: {self.ch[ch]['vars']['shape'].get()} applied")
            self.call(f"state{ch}", self.drv.state, ch)
        elif tag.startswith("out") and ch:
            if err:
                self.ch[ch]["note"].set(f"⚠ output: {err}")
            else:
                self._show_output(ch, bool(res))
                self.owner.log(f"[{self.drv.model}] CH{ch} output {'ON' if res else 'OFF'}")
        else:
            super().handle(tag, res, err, t)


# ── oscilloscope ───────────────────────────────────────────────
class ScopePanel(InstPanel):
    def __init__(self, *a):
        super().__init__(*a)
        n = self.drv.channels
        scroll = sg.ScrollFrame(self.body, width=490)
        scroll.pack(side="left", fill="y", padx=(0, 10))
        left = scroll.interior
        right = ttk.Frame(self.body)
        right.pack(side="left", fill="both", expand=True)

        acq = ttk.Frame(left)
        acq.pack(fill="x", pady=(0, 6))
        for text, fn in (("Run", self.drv.run), ("Stop", self.drv.stop), ("Single", self.drv.single),
                         ("Autoset", self.drv.autoset), ("Trig 50%", self.drv.trigger_level_50)):
            ttk.Button(acq, text=text, width=7, command=lambda f=fn, t=text: self.call(
                "cmd", lambda: (f(), t)[1])).pack(side="left", padx=(0, 4))
        self.run_state = tk.StringVar(value="")
        ttk.Label(acq, textvariable=self.run_state, style="Value.TLabel").pack(side="left", padx=6)

        chf = ttk.LabelFrame(left, text=" Channels ", padding=(8, 2, 8, 6))
        chf.pack(fill="x", pady=(0, 6))
        for j, h in enumerate(("", "On", "V/div", "Coupling", "Position (div)")):
            ttk.Label(chf, text=h, style="Hint.TLabel").grid(row=0, column=j, sticky="w")
        self.chv = {}
        for c in range(1, n + 1):
            v = dict(on=tk.BooleanVar(value=c <= 2), scale=tk.StringVar(value="500m"),
                     coup=tk.StringVar(value="DC"), pos=tk.StringVar(value="0"))
            tk.Label(chf, text=f"CH{c}", fg=SCOPE_COLORS[c], bg=sg.PANEL, font=(sg.FONT, 9, "bold")).grid(
                row=c, column=0, sticky="w", padx=(0, 6))
            ttk.Checkbutton(chf, variable=v["on"]).grid(row=c, column=1, sticky="w")
            ttk.Combobox(chf, textvariable=v["scale"], values=VDIV, width=6).grid(row=c, column=2, sticky="w", padx=2)
            ttk.Combobox(chf, textvariable=v["coup"], values=("DC", "AC"), width=5, state="readonly").grid(
                row=c, column=3, sticky="w", padx=2)
            ttk.Entry(chf, textvariable=v["pos"], width=6).grid(row=c, column=4, sticky="w", padx=2)
            self.chv[c] = v
        ttk.Button(chf, text="Apply channels", command=self.apply_channels).grid(
            row=n + 1, column=0, columnspan=5, sticky="w", pady=(6, 0))

        hf = ttk.LabelFrame(left, text=" Horizontal / trigger / acquisition ", padding=(8, 2, 8, 6))
        hf.pack(fill="x", pady=(0, 6))
        self.hscale, self.record = tk.StringVar(value="400u"), tk.StringVar(value="10000")
        self.tsrc, self.tlevel = tk.StringVar(value="CH1"), tk.StringVar(value="0")
        self.tslope, self.tmode = tk.StringVar(value="rise"), tk.StringVar(value="auto")
        self.amode, self.avg = tk.StringVar(value="sample"), tk.StringVar(value="16")
        rows = [("s/div", ttk.Combobox(hf, textvariable=self.hscale, values=TDIV, width=7)),
                ("Record", ttk.Combobox(hf, textvariable=self.record, width=9, state="readonly",
                                        values=[str(r) for r in self.drv.RECORD_LENGTHS])),
                ("Trig source", ttk.Combobox(hf, textvariable=self.tsrc, width=6, state="readonly",
                                             values=[f"CH{c}" for c in range(1, n + 1)])),
                ("Trig level (V)", ttk.Entry(hf, textvariable=self.tlevel, width=8)),
                ("Slope", ttk.Combobox(hf, textvariable=self.tslope, values=("rise", "fall"), width=6, state="readonly")),
                ("Mode", ttk.Combobox(hf, textvariable=self.tmode, values=("auto", "normal"), width=7, state="readonly")),
                ("Acquire", ttk.Combobox(hf, textvariable=self.amode, values=("sample", "average", "hires"), width=8,
                                         state="readonly")),
                ("Averages", ttk.Entry(hf, textvariable=self.avg, width=6))]
        for i, (label, wid) in enumerate(rows):
            r, c2 = divmod(i, 2)
            ttk.Label(hf, text=label).grid(row=r, column=2 * c2, sticky="w", padx=(0, 4), pady=1)
            wid.grid(row=r, column=2 * c2 + 1, sticky="w", padx=(0, 10), pady=1)
        ttk.Button(hf, text="Apply", command=self.apply_horiz).grid(row=4, column=0, columnspan=4, sticky="w", pady=(6, 0))

        mf = ttk.LabelFrame(left, text=" Measurements ", padding=(8, 2, 8, 6))
        mf.pack(fill="x", pady=(0, 6))
        self.meas = []
        for i in range(4):
            src = tk.StringVar(value=f"CH{1 if i < 2 else 2}")
            typ = tk.StringVar(value=("freq", "pk2pk", "pk2pk", "mean")[i])
            val = tk.StringVar(value="--")
            plot = tk.BooleanVar(value=False)
            ttk.Combobox(mf, textvariable=src, values=[f"CH{c}" for c in range(1, n + 1)], width=5,
                         state="readonly").grid(row=i, column=0, sticky="w", pady=1)
            cb = ttk.Combobox(mf, textvariable=typ, values=self.drv.MEAS_TYPES, width=11, state="readonly")
            cb.grid(row=i, column=1, sticky="w", padx=4)
            ttk.Label(mf, textvariable=val, style="Value.TLabel", width=13).grid(row=i, column=2, sticky="w")
            chk = ttk.Checkbutton(mf, text="main plot", variable=plot, command=lambda k=i: self._plot_toggled(k))
            chk.grid(row=i, column=3, sticky="w")
            cb.bind("<<ComboboxSelected>>", lambda e, k=i: self._plot_toggled(k))
            self.meas.append(dict(src=src, typ=typ, val=val, plot=plot, chk=chk))
        prow = ttk.Frame(mf)
        prow.grid(row=4, column=0, columnspan=4, sticky="w", pady=(4, 0))
        self.mpoll, self.mperiod = tk.BooleanVar(value=False), tk.StringVar(value="1")
        ttk.Checkbutton(prow, text="Update every", variable=self.mpoll, command=self._meas_poll).pack(side="left")
        e = ttk.Entry(prow, textvariable=self.mperiod, width=4)
        e.pack(side="left", padx=4)
        e.bind("<Return>", lambda ev: self._meas_poll())
        ttk.Label(prow, text="s").pack(side="left")
        ttk.Button(prow, text="Measure now", command=lambda: self.call("meas", self._measure, self._slots())).pack(
            side="left", padx=8)
        ttk.Label(mf, style="Hint.TLabel", text="main plot: voltage types only, while the main acquisition runs").grid(
            row=5, column=0, columnspan=4, sticky="w")

        self.console = Console(left, self)
        self.console.pack(fill="x")

        # waveform view
        bar = ttk.Frame(right)
        bar.pack(fill="x")
        self.live = tk.BooleanVar(value=False)
        self.live_btn = tk.Button(bar, text="●  Live", width=10, relief="flat", font=(sg.FONT, 9, "bold"),
                                  bg=sg.ACCENT, fg="white", activebackground="#20694f", command=self._toggle_live)
        self.live_btn.pack(side="left")
        ttk.Button(bar, text="Read once", command=lambda: self.call(
            "wave", self.drv.capture, self._on_channels(), False, False, WAVE_POINTS)).pack(side="left", padx=(6, 0))
        ttk.Button(bar, text="Single + read", command=lambda: self.call(
            "wave", self.drv.capture, self._on_channels(), True, False, WAVE_POINTS)).pack(side="left", padx=4)
        self.screen = tk.BooleanVar(value=True)
        ttk.Checkbutton(bar, text="Scope screen view", variable=self.screen,
                        command=self._redraw).pack(side="left", padx=(12, 0))
        self.fps = tk.StringVar(value="")
        ttk.Label(bar, textvariable=self.fps, style="Hint.TLabel").pack(side="left", padx=8)
        ttk.Button(bar, text="Save CSV…", command=self.save_capture).pack(side="right")
        self.fig = Figure(figsize=(6, 4), dpi=100)
        self.ax = self.fig.add_subplot(1, 1, 1)
        self.fig.subplots_adjust(left=0.1, right=0.98, top=0.95, bottom=0.12)
        self.canvas = FigureCanvasTkAgg(self.fig, master=right)
        tb = NavigationToolbar2Tk(self.canvas, right, pack_toolbar=False)
        tb.update()
        tb.pack(side="bottom", fill="x")
        self.canvas.get_tk_widget().pack(fill="both", expand=True, pady=(4, 0))
        self.last, self.scope_st = None, None
        self._lines, self._mode, self._info, self._draw_job, self._frames = {}, None, None, None, []
        self._draw(None)

    # ── state / apply ───────────────────────────────────────────
    def after_setup(self):
        self.call("state", self.drv.state)

    def apply_channels(self):
        try:
            cfg = [(c, v["on"].get(), ins.parse_si(v["scale"].get()), v["coup"].get(), float(v["pos"].get() or 0))
                   for c, v in self.chv.items()]
        except ValueError as exc:
            self.msg.set(f"⚠ {exc}")
            return

        def job():
            for c, on, scale, coup, pos in cfg:
                self.drv.channel(c, on=on, scale=scale, coupling=coup, position=pos)
            return self.drv.state()
        self.call("state", job)
        if self.live.get():
            self._live_poll()                     # follow the new channel selection

    def apply_horiz(self):
        try:
            hs, rec = ins.parse_si(self.hscale.get()), int(self.record.get())
            lvl, avg = ins.parse_si(self.tlevel.get() or "0"), int(self.avg.get() or 16)
        except ValueError as exc:
            self.msg.set(f"⚠ {exc}")
            return
        src, slope, mode, amode = self.tsrc.get(), self.tslope.get(), self.tmode.get(), self.amode.get()

        def job():
            self.drv.timebase(scale=hs, record_length=rec)
            self.drv.trigger(source=src, level=lvl, slope=slope, mode=mode)
            self.drv.acquisition(amode, avg)
            return self.drv.state()
        self.call("state", job)

    def _fill(self, st):
        for c, s in st["channels"].items():
            v = self.chv[c]
            v["on"].set(s["on"])
            v["scale"].set(si_text(s["scale"]))
            v["coup"].set(s["coupling"][:2])
            v["pos"].set(f"{s['position']:g}")
        self.hscale.set(si_text(st["hscale"]))
        self.record.set(str(st["record"]))
        self.tsrc.set(st["trig_source"])
        self.tlevel.set(f"{st['trig_level']:.4g}")
        self.tslope.set("rise" if st["trig_slope"].startswith("RIS") else "fall")
        self.tmode.set("auto" if st["trig_mode"].startswith("AUTO") else "normal")
        self.amode.set({"AVE": "average", "HIR": "hires"}.get(st["acq_mode"][:3], "sample"))
        self.run_state.set("● running" if st["running"] else "■ stopped")
        self.scope_st = st
        self._redraw()                            # new V/div or s/div: redraw the screen view

    # ── measurements ────────────────────────────────────────────
    def _slots(self):                         # read Tk variables in the GUI thread only
        return [(m["src"].get(), m["typ"].get()) for m in self.meas]

    def _measure(self, slots):
        return [self.drv.measure(typ, src) for src, typ in slots]

    def _meas_poll(self):
        if self.mpoll.get():
            try:
                period = max(float(self.mperiod.get()), 0.2)
            except ValueError:
                period = 1.0
            self.w.set_poll("meas", period, self._measure, self._slots())
        else:
            self.w.clear_poll("meas")

    def _plot_key(self, i):
        return f"{self.drv.model} M{i + 1}"

    def _plot_toggled(self, i):
        m = self.meas[i]
        key = self._plot_key(i)
        if self.drv.unit_of(m["typ"].get()) != "V":
            m["plot"].set(False)
            m["chk"].configure(state="disabled")
        else:
            m["chk"].configure(state="normal")
        if m["plot"].get():
            self.app.register_external(key, f"{self.drv.model} {m['typ'].get()} {m['src'].get()}", "V")
        else:
            self.app.unregister_external(key)
        if self.mpoll.get():
            self._meas_poll()                 # restart the poll with the new slot setup

    # ── waveforms ───────────────────────────────────────────────
    def _on_channels(self):
        return [c for c, v in self.chv.items() if v["on"].get()]

    def _toggle_live(self):
        on = not self.live.get()
        self.live.set(on)
        self.live_btn.configure(text="■  Stop live" if on else "●  Live", bg=sg.DANGER if on else sg.ACCENT,
                                activebackground="#963a2f" if on else "#20694f")
        self._live_poll()

    def _live_poll(self):
        """Live: read the displayed channels back to back (8-bit transfer, scope keeps running)."""
        if self.live.get():
            self._frames = []
            self.w.set_poll("wave", 0.05, self.drv.capture, self._on_channels(), False, True, WAVE_POINTS)
        else:
            self.w.clear_poll("wave")
            self.fps.set("")

    def _redraw(self):
        self._mode = None
        self._draw(self.last)

    def _schedule_draw(self):
        if self._draw_job is None:
            self._draw_job = self.after(15, self._draw_now)

    def _draw_now(self):
        self._draw_job = None
        self._draw(self.last)

    def _draw(self, waves):
        """Normal view: volts vs time. Screen view: divisions on a dark 10 x 8 graticule, like
        the scope itself, with V/div, s/div and the measurement values written on it."""
        ax, screen = self.ax, self.screen.get()
        mode = (screen, tuple(sorted(waves)) if waves else None)
        if mode != self._mode:
            self._mode = mode
            ax.clear()
            self._lines, self._info = {}, None
            if screen:
                self.fig.patch.set_facecolor("#0b1118")
                ax.set_facecolor("#0b1118")
                self.fig.subplots_adjust(left=0.02, right=0.98, top=0.97, bottom=0.03)
                ax.set_ylim(-4, 4)
                ax.set_yticks(np.arange(-4, 5))
                ax.tick_params(length=0, labelbottom=False, labelleft=False)
                ax.grid(True, color="#3a4654", lw=0.6, ls=":")
                for side in ax.spines.values():
                    side.set_color("#5a6878")
                ax.axhline(0, color="#5a6878", lw=0.8)
            else:
                self.fig.patch.set_facecolor("white")
                ax.set_facecolor("white")
                self.fig.subplots_adjust(left=0.1, right=0.98, top=0.95, bottom=0.12)
                ax.grid(True, alpha=0.3)
                ax.tick_params(length=3.5, labelsize=8, labelbottom=True, labelleft=True)
                for side in ax.spines.values():
                    side.set_color("black")
                ax.set_ylabel("Voltage (V)")
            if not waves:
                ax.text(0.5, 0.5, "Press Live, or Read once, to show the scope traces here", ha="center",
                        va="center", transform=ax.transAxes, color="#8fa0b0" if screen else sg.MUTED)
                self.canvas.draw_idle()
                return
            for c in sorted(waves):
                self._lines[c], = ax.plot([], [], color=SCOPE_COLORS[c], lw=1.1, label=f"CH{c}")
            if screen:
                self._info = ax.text(0.01, 0.015, "", transform=ax.transAxes, color="#e8eef3", fontsize=8,
                                     family="monospace", va="bottom")
            else:
                ax.legend(loc="upper right", fontsize=8)
        if not waves:
            return
        span = max(abs(t[-1] - t[0]) for t, _ in waves.values())
        xs, unit = ((1, "s") if span >= 1 else (1e3, "ms") if span >= 1e-3 else (1e6, "µs") if span >= 1e-6
                    else (1e9, "ns"))
        chans = (self.scope_st or {}).get("channels", {})
        for c, (t, v) in waves.items():
            if screen:
                s = chans.get(c)
                scale = s["scale"] if s else max(float(np.max(np.abs(v))) / 3, 1e-3)
                y = v / scale + (s["position"] if s else 0.0)
            else:
                y = v
            x, y = sg.decimate(t * xs, np.asarray(y), 4000)
            self._lines[c].set_data(x, y)
        t0 = min(t[0] for t, _ in waves.values()) * xs
        t1 = max(t[-1] for t, _ in waves.values()) * xs
        if screen:
            ax.set_xlim(t0, t1)
            ax.set_xticks(np.linspace(t0, t1, 11))
            lines = ["   ".join(f"CH{c} {ins.fmt_si(chans[c]['scale'], 'V', 3)}/div" for c in sorted(waves)
                               if c in chans)]
            if self.scope_st:
                lines[0] += f"   {ins.fmt_si(self.scope_st['hscale'], 's', 3)}/div"
            vals = [f"{m['src'].get()} {m['typ'].get()[:4].lower()} {m['val'].get()}" for m in self.meas
                    if m["val"].get() not in ("--", "no value")]
            if vals:
                lines.append("   ".join(vals))
            self._info.set_text("\n".join(reversed(lines)))
        else:
            ax.set_xlim(t0, t1)
            ax.relim()
            ax.autoscale_view(scalex=False)
            ax.set_xlabel(f"Time ({unit})")
        self.canvas.draw_idle()

    def save_capture(self):
        if not self.last:
            messagebox.showinfo("Save capture", "Read a waveform first.", parent=self.owner.win)
            return
        os.makedirs(sg.RESULTS_DIR, exist_ok=True)
        path = filedialog.asksaveasfilename(
            parent=self.owner.win, title="Save scope capture", initialdir=sg.RESULTS_DIR,
            initialfile=f"{self.drv.model}_{datetime.now():%Y%m%d_%H%M%S}.csv", defaultextension=".csv",
            filetypes=[("CSV", "*.csv")])
        if not path:
            return
        chans = sorted(self.last)
        n = max(len(self.last[c][0]) for c in chans)
        with open(path, "w", newline="", encoding="utf-8-sig") as f:
            w = csv.writer(f)
            w.writerow([f"# {self.drv.info.get('idn', '')}"])
            w.writerow(sum(([f"ch{c}_time_s", f"ch{c}_voltage_V"] for c in chans), []))
            for i in range(n):
                row = []
                for c in chans:
                    t, v = self.last[c]
                    row += [f"{t[i]:.9g}", f"{v[i]:.6g}"] if i < len(t) else ["", ""]
                w.writerow(row)
        self.fig.savefig(os.path.splitext(path)[0] + ".png", dpi=150, facecolor="white")
        self.owner.log(f"[{self.drv.model}] capture saved: {path} (+ .png)")

    # ── results ─────────────────────────────────────────────────
    def handle(self, tag, res, err, t):
        if err:
            self.msg.set(f"⚠ {tag}: {err}")
            if tag == "wave" and self.live.get():
                self._toggle_live()
            return
        if tag == "state":
            self._fill(res)
            self.msg.set("Settings read from the scope.")
        elif tag == "cmd":
            self.msg.set(f"{res} sent.")
            self.call("state", self.drv.state)
        elif tag == "meas":
            for i, (m, val) in enumerate(zip(self.meas, res)):
                unit = self.drv.unit_of(m["typ"].get()) or "V"
                m["val"].set(ins.fmt_si(val, unit) if val is not None else "no value")
                self.emit(self._plot_key(i), t, val)
        elif tag == "wave":
            self.last = res
            self._schedule_draw()                 # coalesce: draw only the newest frame
            if self.live.get():
                now = time.perf_counter()
                self._frames = [x for x in self._frames if now - x < 2.0] + [now]
                if len(self._frames) > 1:
                    self.fps.set(f"live · {(len(self._frames) - 1) / (self._frames[-1] - self._frames[0]):.1f} frames/s")
            else:
                self.msg.set(f"Waveforms read at {datetime.now():%H:%M:%S}.")

    def before_close(self):
        self.live.set(False)
        self.w.clear_poll("wave")
        for i in range(len(self.meas)):
            self.app.unregister_external(self._plot_key(i))


# ── multimeter ─────────────────────────────────────────────────
class DMMPanel(InstPanel):
    def __init__(self, *a):
        super().__init__(*a)
        left = ttk.Frame(self.body)
        left.pack(side="left", fill="y", padx=(0, 10))
        right = ttk.Frame(self.body)
        right.pack(side="left", fill="both", expand=True)

        cfg = ttk.LabelFrame(left, text=" Measurement ", padding=(8, 2, 8, 6))
        cfg.pack(fill="x", pady=(0, 6))
        self.func, self.rng, self.nplc = tk.StringVar(value="DC voltage"), tk.StringVar(value="AUTO"), tk.StringVar(value="1")
        ttk.Label(cfg, text="Function").grid(row=0, column=0, sticky="w")
        cb = ttk.Combobox(cfg, textvariable=self.func, values=list(self.drv.FUNCS), width=14, state="readonly")
        cb.grid(row=0, column=1, sticky="w", padx=4, pady=1)
        cb.bind("<<ComboboxSelected>>", lambda e: self._func_changed())
        ttk.Label(cfg, text="Range").grid(row=1, column=0, sticky="w")
        self.rng_cb = ttk.Combobox(cfg, textvariable=self.rng, width=14)
        self.rng_cb.grid(row=1, column=1, sticky="w", padx=4, pady=1)
        ttk.Label(cfg, text="NPLC").grid(row=2, column=0, sticky="w")
        self.nplc_e = ttk.Entry(cfg, textvariable=self.nplc, width=8)
        self.nplc_e.grid(row=2, column=1, sticky="w", padx=4, pady=1)
        ttk.Button(cfg, text="Apply", style="Accent.TButton", command=self.apply).grid(row=3, column=0, sticky="w", pady=(6, 0))
        self.term = tk.StringVar(value="terminals: ?")
        ttk.Label(cfg, textvariable=self.term, style="Hint.TLabel").grid(row=3, column=1, sticky="w", pady=(6, 0))

        disp = ttk.LabelFrame(left, text=" Reading ", padding=(8, 2, 8, 6))
        disp.pack(fill="x", pady=(0, 6))
        self.reading = tk.StringVar(value="--")
        tk.Label(disp, textvariable=self.reading, font=("Consolas", 24, "bold"), fg="#1e5b49", bg=sg.PANEL,
                 width=15, anchor="e").pack(fill="x")
        row = ttk.Frame(disp)
        row.pack(fill="x", pady=(4, 0))
        ttk.Button(row, text="Read once", command=lambda: self.call("read", self.drv.read)).pack(side="left")
        self.cont, self.period = tk.BooleanVar(value=False), tk.StringVar(value="0.5")
        ttk.Checkbutton(row, text="Continuous every", variable=self.cont, command=self._poll).pack(side="left", padx=(10, 0))
        e = ttk.Entry(row, textvariable=self.period, width=5)
        e.pack(side="left", padx=4)
        e.bind("<Return>", lambda ev: self._poll())
        ttk.Label(row, text="s").pack(side="left")
        self.stats = tk.StringVar(value="n = 0")
        ttk.Label(disp, textvariable=self.stats, style="Value.TLabel", justify="left").pack(anchor="w", pady=(6, 0))
        row2 = ttk.Frame(disp)
        row2.pack(fill="x", pady=(4, 0))
        ttk.Button(row2, text="Clear log", command=self.reset).pack(side="left")
        ttk.Button(row2, text="Save log…", command=self.save_log).pack(side="left", padx=4)
        self.to_main = tk.BooleanVar(value=False)
        self.main_chk = ttk.Checkbutton(row2, text="Show in main plot", variable=self.to_main, command=self._main_toggled)
        self.main_chk.pack(side="left", padx=(10, 0))
        ttk.Label(disp, style="Hint.TLabel", wraplength=330, justify="left", text=(
            "Main plot: voltage on the V axis, current on the µA axis, recorded while the main "
            "acquisition runs.")).pack(anchor="w", pady=(4, 0))

        self.console = Console(left, self)
        self.console.pack(fill="x")

        self.fig = Figure(figsize=(6, 4), dpi=100)
        self.ax = self.fig.add_subplot(1, 1, 1)
        self.fig.subplots_adjust(left=0.13, right=0.98, top=0.95, bottom=0.12)
        self.canvas = FigureCanvasTkAgg(self.fig, master=right)
        tb = NavigationToolbar2Tk(self.canvas, right, pack_toolbar=False)
        tb.update()
        tb.pack(side="bottom", fill="x")
        self.canvas.get_tk_widget().pack(fill="both", expand=True)
        self.line, = self.ax.plot([], [], ".-", color=sg.ACCENT, lw=1, ms=3)
        self.ax.grid(True, alpha=0.3)
        self.ax.set_xlabel("Time (s)")
        self.log_t, self.log_v, self.t0 = [], [], None
        self._func_changed()

    def unit(self):
        return self.drv.FUNCS[self.func.get()][2]

    def _func_changed(self):
        func, sub, unit, has_nplc, ranges = self.drv.FUNCS[self.func.get()]
        self.rng_cb.configure(values=("AUTO",) + ranges, state="normal" if sub else "disabled")
        if self.rng.get() != "AUTO" and self.rng.get() not in ranges:
            self.rng.set("AUTO")
        self.nplc_e.configure(state="normal" if has_nplc else "disabled")
        self.ax.set_ylabel(f"{self.func.get()} ({unit})")
        self.main_chk.configure(state="normal" if unit in ("V", "A") else "disabled")
        if unit not in ("V", "A"):
            self.to_main.set(False)
        self._main_toggled()
        self.canvas.draw_idle()

    def after_setup(self):
        self.call("state", self.drv.state)

    def apply(self):
        self.reset()
        self._func_changed()
        self.call("apply", self.drv.configure, self.func.get(), self.rng.get(), self.nplc.get())

    def _poll(self):
        if self.cont.get():
            try:
                period = max(float(self.period.get()), 0.05)
            except ValueError:
                period = 0.5
            self.w.set_poll("read", period, self.drv.read)
        else:
            self.w.clear_poll("read")

    def _main_key(self):
        return f"{self.drv.model} DMM"

    def _main_toggled(self):
        key = self._main_key()
        if self.to_main.get():
            unit = self.unit()
            self.app.register_external(key, f"{self.drv.model} {self.func.get()}", "µA" if unit == "A" else "V")
        else:
            self.app.unregister_external(key)

    def reset(self):
        self.log_t, self.log_v, self.t0 = [], [], None
        self.stats.set("n = 0")
        self.line.set_data([], [])
        self.canvas.draw_idle()

    def save_log(self):
        if not self.log_v:
            messagebox.showinfo("Save log", "No readings yet.", parent=self.owner.win)
            return
        os.makedirs(sg.RESULTS_DIR, exist_ok=True)
        path = filedialog.asksaveasfilename(
            parent=self.owner.win, title="Save DMM log", initialdir=sg.RESULTS_DIR,
            initialfile=f"{self.drv.model}_{datetime.now():%Y%m%d_%H%M%S}.csv", defaultextension=".csv",
            filetypes=[("CSV", "*.csv")])
        if path:
            with open(path, "w", newline="", encoding="utf-8-sig") as f:
                w = csv.writer(f)
                w.writerow([f"# {self.drv.info.get('idn', '')}; {self.func.get()}; range {self.rng.get()}; "
                            f"NPLC {self.nplc.get()}"])
                w.writerow(["time_s", f"value_{self.unit()}"])
                w.writerows([f"{a:.4f}", f"{b:.9g}"] for a, b in zip(self.log_t, self.log_v))
            self.owner.log(f"[{self.drv.model}] log saved: {path}")

    def handle(self, tag, res, err, t):
        if err:
            self.msg.set(f"⚠ {tag}: {err}")
            if tag == "read":
                self.cont.set(False)
                self.w.clear_poll("read")
            return
        if tag == "state":
            self.func.set(res["function"])
            self.term.set(f"terminals: {res['terminals']}")
            self._func_changed()
            self.msg.set("Settings read from the meter.")
        elif tag == "apply":
            self.msg.set(f"{self.func.get()} applied.")
            self.owner.log(f"[{self.drv.model}] {self.func.get()}, range {self.rng.get()}, NPLC {self.nplc.get()}")
        elif tag == "read":
            unit = self.unit()
            if res is None:
                self.reading.set("OVERFLOW")
                return
            self.reading.set(ins.fmt_si(res, unit, 7))
            if self.t0 is None:
                self.t0 = t
            self.log_t.append(t - self.t0)
            self.log_v.append(res)
            v = np.asarray(self.log_v)
            self.stats.set(f"n = {len(v)}   mean {ins.fmt_si(v.mean(), unit, 7)}\n"
                           f"std {ins.fmt_si(v.std(), unit, 3)}   min {ins.fmt_si(v.min(), unit, 6)}   "
                           f"max {ins.fmt_si(v.max(), unit, 6)}")
            self.line.set_data(self.log_t, self.log_v)
            self.ax.relim()
            self.ax.autoscale_view()
            self.canvas.draw_idle()
            self.emit(self._main_key(), t, res * 1e6 if unit == "A" else res)

    def before_close(self):
        self.app.unregister_external(self._main_key())
