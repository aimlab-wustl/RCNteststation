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
"""Adaptive Bode measurement of a non-inverting op-amp stage (MCP6002 by default).

The settings are in BodeConfig, so the GUI can change them. Nothing here touches Tk: the
GUI runs BodeEngine in a thread and receives events through `emit(kind, data)`.

Hardware access is passed in, so the GUI can route it through its own device threads:
  run_ni(fn)                  runs fn(device_name) where the NI DAQ may be used, returns its result
  set_dac(chip, ch, volts)    writes one DAC80508 output (through the STM32 or the NI DAQ)

Stages (same flow as the LM741 adaptive AC sweep)
  0  bias:       bias DAC = trim DAC = V_BIAS, then the trim DAC cancels the op-amp offset
  1  passband:   a few low frequencies -> G0, target = G0 - 3 dB
  2  coarse:     log sweep
  3  bracket:    the two coarse points around the target
  4  adaptive:   next frequency from the GP:
                   two_phase (default)
                     4a explore : argmax  sigma_n * (1 + lambda * c_n)  over the whole sweep, explore_n
                                  points. Uncertainty gates the score, so each point goes to the most
                                  uncertain place left (the GP is refit after every point) and the slope
                                  only boosts places where the gain changes. explore_form = "additive"
                                  uses the sum sigma_n + lambda * c_n instead; that sum can pick a
                                  spot right next to a measured point if the slope there is high.
                     4b focus   : argmax  sigma_n/max sigma_n + gamma * t_n     around the -3 dB bracket,
                                  re-found from every point so far, focus_n points
                   poster  : argmax  sigma_n(u)/max sigma_n + lambda * c_n(u) + gamma * t_n(u),
                             c_n = |d mu_n / du| / max  (local response change, u = log10 f),
                             t_n = exp(-((mu_n - target) / w)^2 / 2)  (near the -3 dB gain);
                             gamma = 0 leaves sigma_n + lambda * c_n
                   target  : argmax  sigma_n/max sigma_n + lambda * exp(-((mu_n - target)/1 dB)^2 / 2)
                   ax      : Ax / BoTorch minimising (gain - target)^2
  5  analysis:   GP posterior -> f-3dB with a 95% interval; single-pole fit -> f_p, GBW, delay
"""

import csv
import math
import threading
import time
from dataclasses import asdict, dataclass, fields
from datetime import datetime

import numpy as np

REFINERS = {"two_phase": "Two-phase: explore, then −3 dB", "poster": "One-phase: σ + slope + −3 dB",
            "target": "σ + λ·closeness to −3 dB", "ax": "Ax / BoTorch"}
PHASE_TEXT = {
    "explore": "σn/max σn · (1 + λ·|dμn/du|/max)",
    "explore_add": "σn/max σn + λ·|dμn/du|/max",
    "focus": "σn/max σn + γ·exp(−(μn − target)²/2w²)",
    "combined": "σn/max σn + λ·|dμn/du|/max + γ·exp(−(μn − target)²/2w²)",
    "target": "σn/max σn + λ·exp(−(μn − target)²/2 dB²)",
}


@dataclass
class BodeConfig:
    dut: str = "MCP6002"
    ao_ch: int = 1                          # NI AO that plays the sine (through Ra)
    ai_out: int = 0                         # NI AI on the op-amp output
    ai_in: int = -1                         # NI AI on the AO pin; -1 = use the commanded sine
    bias_dac: tuple = (1, 1)                # (chip, ch)
    trim_dac: tuple = (1, 2)                # (chip, ch); use_trim False = R1 goes to the bias DAC
    use_trim: bool = True
    v_bias: float = 2.5
    ao_amplitude: float = 1.0               # V peak at the AO pin
    r1: float = 1e3
    r2: float = 100e3
    ra: float = 10e3
    rb: float = 100.0
    gbw_datasheet: float = 1e6
    ai_range: tuple = (-5.0, 5.0)
    conv_rate: float = 400e3                # two-channel mode: AI_OUT sampled 1/conv_rate after AI_IN
    passband_hz: tuple = (100.0, 200.0, 500.0)
    coarse_start: float = 1e3
    coarse_stop: float = 60e3
    coarse_n: int = 10
    bo_n: int = 10
    refiner: str = "two_phase"
    explore_n: int = 5                      # two-phase: points chosen by sigma + lambda*slope
    focus_n: int = 5                        # two-phase: points chosen by sigma + gamma*near -3 dB
    explore_range: str = "full"             # two-phase explore range: the full sweep or the -3 dB bracket
    explore_form: str = "gated"             # gated: sigma*(1 + lambda*c); additive: sigma + lambda*c
    lam: float = 1.0                        # lambda: weight of the local response change
    gamma: float = 1.0                      # weight of "near -3 dB" (0 = off)
    target_width_db: float = 1.0            # w: how wide "near -3 dB" is, in dB
    min_spacing_dec: float = 0.012          # no two adaptive points closer than this (decades)
    adaptive_range: str = "bracket"         # bracket: around the coarse -3 dB pair; full: whole sweep
    dc_sweep: bool = False
    dense: bool = False
    dense_n: int = 40
    out_window: tuple = (0.8, 4.2)          # OUT must sit inside this after the trim

    @property
    def divider(self):
        return self.rb / (self.ra + self.rb)

    @property
    def g_nominal(self):
        return 1 + self.r2 / self.r1

    @property
    def trim(self):
        return tuple(self.trim_dac) if self.use_trim else None

    @property
    def single(self):
        return self.ai_in is None or self.ai_in < 0

    def to_dict(self):
        return asdict(self)

    @classmethod
    def from_dict(cls, d):
        names = {f.name for f in fields(cls)}
        kw = {}
        for k, v in (d or {}).items():
            if k in names:
                kw[k] = tuple(v) if isinstance(v, list) else v
        return cls(**kw)


class Stopped(Exception):
    pass


# ════════════════════════════════════════════════════════════════
# Measurement
# ════════════════════════════════════════════════════════════════

def plan(f_req):
    """AO sample rate and buffer for one frequency. The AO buffer holds a whole number of
    cycles, so the real frequency is m * fs_ao / n_ao."""
    fs_ao = min(250e3, max(1e3, f_req * 2000))
    m = max(1, int(4000 * f_req / fs_ao))
    n_ao = max(int(round(m * fs_ao / f_req)), 4)
    return fs_ao, m, n_ao


def capture_len(f, fs):
    """(samples to skip while the output settles, samples to fit)."""
    cycles = 20 if f >= 500 else 8
    n_fit = int(min(max(cycles / f * fs, 2000), 100_000))
    n_skip = int(max(0.03, 10 / f) * fs)
    return n_skip, n_fit


def fit_sine(t, y, f):
    """Least-squares a*sin + b*cos + c at a known frequency."""
    w = 2 * np.pi * f
    x = np.column_stack((np.sin(w * t), np.cos(w * t), np.ones_like(t)))
    (a, b, c), *_ = np.linalg.lstsq(x, y, rcond=None)
    fit = x @ (a, b, c)
    ss_tot = np.sum((y - y.mean()) ** 2)
    r2 = 1 - np.sum((y - fit) ** 2) / ss_tot if ss_tot > 0 else 0.0
    return math.hypot(a, b), math.degrees(math.atan2(b, a)), c, r2


def wrap(deg):
    return (deg + 180.0) % 360.0 - 180.0


def result(cfg, f, a_in, p_in, r2_in, a_out, p_out, dc_out, r2_out, x_out):
    gain = a_out / (a_in * cfg.divider)
    return dict(frequency_hz=f, gain_db=20 * math.log10(max(gain, 1e-12)), gain_vv=gain,
                phase_raw_deg=wrap(p_out - p_in), phase_deg=wrap(p_out - p_in), amp_in_v=a_in, amp_out_v=a_out,
                dc_out_v=dc_out, out_min_v=float(np.min(x_out)), out_max_v=float(np.max(x_out)),
                r2_in=r2_in, r2_out=r2_out)


def analyze_two(cfg, f, t, x_in, x_out, skew):
    a_in, p_in, _, r2_in = fit_sine(t, x_in, f)
    a_out, p_out, dc_out, r2_out = fit_sine(t + skew, x_out, f)
    return result(cfg, f, a_in, p_in, r2_in, a_out, p_out, dc_out, r2_out, x_out)


def analyze_single(cfg, f, k, x_out, fs):
    """Only OUT is measured; AI sample k is taken on AO update k (shared sample clock), so the
    input is the commanded sine, corrected for the DAC zero-order hold (sinc, half a sample)."""
    a_out, p_out, dc_out, r2_out = fit_sine(k / fs, x_out, f)
    a_in = cfg.ao_amplitude * np.sinc(f / fs)
    p_in = -180.0 * f / fs
    return result(cfg, f, a_in, p_in, 1.0, a_out, p_out, dc_out, r2_out, x_out)


class NIBench:
    """NI USB-6212: ao_ch plays the sine; ai_out reads OUT (and ai_in the input, if set).
    Every call runs through run_ni(fn), which hands fn the device name."""


    def __init__(self, cfg, run_ni):
        self.cfg, self.run_ni = cfg, run_ni

    def _channels(self, dev):
        c = self.cfg
        chans = [c.ai_out] if c.single else [c.ai_in, c.ai_out]
        return ", ".join(f"{dev}/ai{x}" for x in chans)

    def _add_ai(self, task, dev):
        from nidaqmx.constants import TerminalConfiguration
        task.ai_channels.add_ai_voltage_chan(self._channels(dev), min_val=self.cfg.ai_range[0],
                                             max_val=self.cfg.ai_range[1], terminal_config=TerminalConfiguration.RSE)

    def _add_ao(self, task, dev):
        task.ao_channels.add_ao_voltage_chan(f"{dev}/ao{self.cfg.ao_ch}", min_val=0.0, max_val=5.0)

    def idle(self):
        """AO -> bias (DC), so the amplifier sits at its operating point."""
        import nidaqmx

        def job(dev):
            with nidaqmx.Task() as ao:
                self._add_ao(ao, dev)
                ao.write(self.cfg.v_bias)
        self.run_ni(job)

    def read_dc(self, seconds=0.1):
        """(input DC or None, OUT DC)"""
        import nidaqmx
        from nidaqmx.constants import AcquisitionType

        def job(dev):
            with nidaqmx.Task() as ai:
                n = int(10e3 * seconds)
                self._add_ai(ai, dev)
                ai.timing.cfg_samp_clk_timing(10e3, sample_mode=AcquisitionType.FINITE, samps_per_chan=n)
                d = np.atleast_2d(np.asarray(ai.read(number_of_samples_per_channel=n, timeout=5.0)))
            return (None if self.cfg.single else float(d[0].mean())), float(d[-1].mean())
        return self.run_ni(job)

    def measure(self, f_req):
        import nidaqmx
        from nidaqmx.constants import AcquisitionType
        c = self.cfg

        def job(dev):
            fs, m, n_ao = plan(f_req)
            with nidaqmx.Task() as ao, nidaqmx.Task() as ai:
                self._add_ao(ao, dev)
                ao.timing.cfg_samp_clk_timing(fs, sample_mode=AcquisitionType.CONTINUOUS, samps_per_chan=n_ao)
                fs = ao.timing.samp_clk_rate                       # coerced to the timebase
                f = m * fs / n_ao
                k = np.arange(n_ao)
                ao.write(c.v_bias + c.ao_amplitude * np.sin(2 * np.pi * m * k / n_ao), auto_start=False)
                self._add_ai(ai, dev)
                if c.single:
                    # AI clocked by the AO update clock, armed before AO starts: sample k <-> update k
                    n_skip, n_fit = capture_len(f, fs)
                    ai.timing.cfg_samp_clk_timing(fs, source=f"/{dev}/ao/SampleClock",
                                                  sample_mode=AcquisitionType.FINITE, samps_per_chan=n_skip + n_fit)
                    ai.start()
                    ao.start()
                    d = np.asarray(ai.read(number_of_samples_per_channel=n_skip + n_fit,
                                           timeout=(n_skip + n_fit) / fs + 5)).ravel()
                    ao.stop()
                    return analyze_single(c, f, np.arange(n_skip, n_skip + n_fit), d[n_skip:], fs)
                fs_ai = min(200e3, max(2e3, f * 100))
                n_skip, n_fit = capture_len(f, fs_ai)
                ai.timing.cfg_samp_clk_timing(fs_ai, sample_mode=AcquisitionType.FINITE, samps_per_chan=n_fit)
                ai.timing.ai_conv_rate = c.conv_rate
                fs_ai, conv = ai.timing.samp_clk_rate, ai.timing.ai_conv_rate
                ao.start()
                time.sleep(n_skip / fs_ai)                          # let the output settle
                d = np.asarray(ai.read(number_of_samples_per_channel=n_fit, timeout=n_fit / fs_ai + 5))
                ao.stop()
            return analyze_two(c, f, np.arange(n_fit) / fs_ai, d[0], d[1], 1.0 / conv)
        return self.run_ni(job)


# ════════════════════════════════════════════════════════════════
# GP (numpy), acquisition and estimates
# ════════════════════════════════════════════════════════════════

GP_NOISES = (1e-8, 1e-7, 1e-6, 1e-5, 1e-4, 1e-3, 1e-2)   # normalized noise variances tried by the fit


class GP:
    """RBF Gaussian process on x = log10(f), hyper-parameters by marginal likelihood.
    The noise grid goes down to 1e-8 of the data variance (about 0.0005 dB for a 5 dB spread):
    with a floor of 1e-4 (0.05 dB) the fitted noise swamped the real repeatability, sigma came
    out flat along the axis and could not tell measured spots from gaps."""

    def __init__(self, x, y):
        self.x = np.asarray(x, float)
        self.mu0, self.sd0 = float(np.mean(y)), float(np.std(y) or 1.0)
        self.y = (np.asarray(y, float) - self.mu0) / self.sd0
        best = None
        for ell in np.geomspace(0.08, 2.0, 25):
            for noise in GP_NOISES:
                ll = self._loglik(ell, noise)
                if best is None or ll > best[0]:
                    best = (ll, ell, noise)
        _, self.ell, self.noise = best
        self._factor()

    def _k(self, a, b, ell):
        return np.exp(-0.5 * (a[:, None] - b[None, :]) ** 2 / ell ** 2)

    def _loglik(self, ell, noise):
        k = self._k(self.x, self.x, ell) + noise * np.eye(len(self.x))
        try:
            lo = np.linalg.cholesky(k)
        except np.linalg.LinAlgError:
            return -np.inf
        alpha = np.linalg.solve(lo.T, np.linalg.solve(lo, self.y))
        return -0.5 * self.y @ alpha - np.log(np.diag(lo)).sum()

    def _factor(self):
        k = self._k(self.x, self.x, self.ell) + self.noise * np.eye(len(self.x))
        self.lo = np.linalg.cholesky(k)
        self.alpha = np.linalg.solve(self.lo.T, np.linalg.solve(self.lo, self.y))

    def predict(self, xs, full_cov=False):
        ks = self._k(xs, self.x, self.ell)
        mu = ks @ self.alpha
        v = np.linalg.solve(self.lo, ks.T)
        if full_cov:
            cov = self._k(xs, xs, self.ell) - v.T @ v
            return self.mu0 + self.sd0 * mu, self.sd0 ** 2 * cov
        var = np.clip(1.0 - np.sum(v ** 2, axis=0), 1e-12, None)
        return self.mu0 + self.sd0 * mu, self.sd0 * np.sqrt(var)


def _norm(v):
    m = float(np.nanmax(v)) if len(v) else 0.0
    return v / m if np.isfinite(m) and m > 0 else np.zeros_like(v)


def acquisition(rows, target, lo, hi, cfg, mode):
    """Score of every candidate frequency in [lo, hi].
    mode: explore (sigma + lambda*c), focus (sigma + gamma*t), combined (all three) or
    target (sigma + lambda*closeness, 1 dB wide). Returns the weighted terms, the score and
    the chosen frequency."""
    x = np.log10([r["frequency_hz"] for r in rows])
    gp = GP(x, [r["gain_db"] for r in rows])
    u = np.linspace(np.log10(lo), np.log10(hi), 400)
    mu, sd = gp.predict(u)
    sigma_n = _norm(sd)
    c_n = _norm(np.abs(np.gradient(mu, u)))                # local response change, |d mu / du|
    if mode == "target":
        t_n = np.exp(-0.5 * ((mu - target) / 1.0) ** 2)
        wc, wt = 0.0, cfg.lam
    else:
        t_n = np.exp(-0.5 * ((mu - target) / max(cfg.target_width_db, 1e-3)) ** 2)    # near -3 dB
        wc = cfg.lam if mode in ("explore", "combined") else 0.0
        wt = cfg.gamma if mode in ("focus", "combined") else 0.0
    if mode == "explore" and cfg.explore_form != "additive":
        score = sigma_n * (1.0 + wc * c_n)                  # uncertainty first, boosted where the gain changes
    else:
        score = sigma_n + wc * c_n + wt * t_n
    too_close = np.min(np.abs(u[:, None] - x[None, :]), axis=1) < cfg.min_spacing_dec
    masked = np.where(too_close, -np.inf, score)
    i = int(np.argmax(masked))
    return dict(u=u, sigma_n=sigma_n, c_w=wc * c_n, t_w=wt * t_n, wc=wc, wt=wt, score=score, blocked=too_close,
                next_hz=float(10 ** u[i]), mode=mode, form=cfg.explore_form if mode == "explore" else "additive")


def phase_text(cfg, mode):
    if mode == "explore":
        return PHASE_TEXT["explore_add" if cfg.explore_form == "additive" else "explore"]
    return PHASE_TEXT[mode]


def bracket(rows, target, default):
    """(lo, hi) around the first downward -3 dB crossing in the measured points, 1.3x wider."""
    pts = sorted(rows, key=lambda r: r["frequency_hz"])
    for a, b in zip(pts, pts[1:]):
        if a["gain_db"] >= target > b["gain_db"]:
            return a["frequency_hz"] / 1.3, b["frequency_hz"] * 1.3, True
    return default[0], default[1], False


def f3db_posterior(rows, target, u, samples=400):
    """GP on all points -> mean, sd on u, and f-3dB samples from posterior draws."""
    x = np.log10([r["frequency_hz"] for r in rows])
    gp = GP(x, [r["gain_db"] for r in rows])
    mean, sd = gp.predict(u)
    f3 = np.array([])
    if target is not None:
        mu, cov = gp.predict(u, full_cov=True)
        rng = np.random.default_rng(0)
        try:
            draws = rng.multivariate_normal(mu, cov + 1e-9 * np.eye(len(u)), size=samples, method="cholesky")
        except np.linalg.LinAlgError:                     # tiny noise: covariance only semi-definite
            draws = rng.multivariate_normal(mu, (cov + cov.T) / 2, size=samples, method="eigh")
        out = []
        for d in draws:
            idx = np.where((d[:-1] >= target) & (d[1:] < target))[0]
            if len(idx):
                i = idx[0]
                frac = (d[i] - target) / (d[i] - d[i + 1])
                out.append(10 ** (u[i] + frac * (u[i + 1] - u[i])))
        f3 = np.array(out)
    return mean, sd, f3


def single_pole_fit(rows, fit_delay):
    """G / (1 + j f/f_p), times exp(j 2 pi f tau) when the phase carries an unknown fixed timing
    offset tau (single-channel mode). Returns G, f_p, tau."""
    from scipy.optimize import least_squares
    f = np.array([r["frequency_hz"] for r in rows])
    h = np.array([r["gain_vv"] * np.exp(1j * np.radians(r["phase_raw_deg"])) for r in rows])

    def res(p):
        model = p[0] / (1 + 1j * f / 10 ** p[1])
        if fit_delay:
            model = model * np.exp(2j * np.pi * f * p[2] * 1e-6)
        e = (model - h) / np.abs(h)
        return np.concatenate([e.real, e.imag])

    p0 = [abs(h[0]), np.log10(1e4)] + ([0.0] if fit_delay else [])
    sol = least_squares(res, p0)
    tau = sol.x[2] * 1e-6 if fit_delay else 0.0
    return float(sol.x[0]), float(10 ** sol.x[1]), float(tau)


def remove_delay(rows, tau):
    for r in rows:
        r["phase_deg"] = wrap(r["phase_raw_deg"] - 360.0 * r["frequency_hz"] * tau)


# ════════════════════════════════════════════════════════════════
# Engine
# ════════════════════════════════════════════════════════════════

class BodeEngine(threading.Thread):
    """mode: "sweep" (full run), "bias" (stage 0 only) or ("one", f_hz)."""

    def __init__(self, cfg, bench, set_dac, emit, mode="sweep"):
        super().__init__(daemon=True, name="bode")
        self.cfg, self.bench, self.set_dac_hw, self.emit = cfg, bench, set_dac, emit
        self.mode = mode
        self.stop_event = threading.Event()
        self.rows, self.dense, self.dc_rows = [], None, None
        self.g0 = self.target = None
        self.lo, self.hi = cfg.coarse_start, cfg.coarse_stop
        f_lo = min(list(cfg.passband_hz) + [cfg.coarse_start])
        self.u_plot = np.linspace(np.log10(f_lo), np.log10(cfg.coarse_stop), 300)
        self.t_start = time.perf_counter()
        self.summary = None

    # ── helpers ─────────────────────────────────────────────────
    def log(self, text):
        self.emit("log", text)

    def stop(self):
        self.stop_event.set()

    def _check(self):
        if self.stop_event.is_set():
            raise Stopped()

    def set_dac(self, dac, v):
        self.set_dac_hw(dac[0], dac[1], float(v))

    # ── stage 0 ─────────────────────────────────────────────────
    def bias_setup(self):
        c = self.cfg
        self.emit("stage", "bias")
        self.set_dac(tuple(c.bias_dac), c.v_bias)
        if c.trim:
            self.set_dac(c.trim, c.v_bias)
        self.bench.idle()
        time.sleep(0.2)
        _, out0 = self.bench.read_dc()
        self.log(f"OUT at DC before trim: {out0:.4f} V  (input offset ~ {(out0 - c.v_bias) / c.g_nominal * 1e3:+.2f} mV)")
        if c.trim:
            v_trim = c.v_bias + (out0 - c.v_bias) / (c.r2 / c.r1)
            self.set_dac(c.trim, v_trim)
            time.sleep(0.2)
            _, out1 = self.bench.read_dc()
            self.log(f"DAC {c.trim[0]}_{c.trim[1]} -> {v_trim:.4f} V;  OUT now {out1:.4f} V")
            out0 = out1
        self.emit("bias", out0)
        if not c.out_window[0] < out0 < c.out_window[1]:
            raise RuntimeError(f"OUT sits at {out0:.2f} V: check the wiring and the +5 V supply before the AC sweep")
        return out0

    def dc_transfer(self, span=0.04, n=81):
        c = self.cfg
        self.emit("stage", "dc")
        rows = []
        for v in np.linspace(c.v_bias - span, c.v_bias + span, n):
            self._check()
            self.set_dac(tuple(c.bias_dac), float(v))
            time.sleep(0.005)
            _, out = self.bench.read_dc(0.02)
            vplus = c.v_bias * c.divider + v * (1 - c.divider)
            rows.append((vplus - c.v_bias, out))
            if len(rows) % 10 == 0:
                self.emit("dc", np.array(rows))
        self.set_dac(tuple(c.bias_dac), c.v_bias)
        self.dc_rows = np.array(rows)
        self.emit("dc", self.dc_rows)

    # ── measurement + live estimate ─────────────────────────────
    def measure(self, f, stage):
        self._check()
        r = self.bench.measure(f)
        r.update(stage=stage, n=len(self.rows) + 1, t_s=time.perf_counter() - self.t_start)
        self.rows.append(r)
        self.emit("point", dict(r))
        self.estimate()
        return r

    def estimate(self, final=False):
        """GP mean/band, f-3dB samples and (when there are enough points) the single-pole fit."""
        rows = self.rows
        if len(rows) < 3:
            return None
        est = dict(u=self.u_plot, n=len(rows), g0=self.g0, target=self.target, final=final)
        try:
            est["mean"], est["sd"], f3 = f3db_posterior(rows, self.target, self.u_plot)
        except Exception as exc:                          # degenerate data: keep the run going
            self.log(f"GP update skipped: {exc}")
            return None
        if len(f3):
            est["f3"] = (float(np.median(f3)), float(np.percentile(f3, 2.5)), float(np.percentile(f3, 97.5)))
            est["f3_frac"] = len(f3) / 400
        if self.target is not None and len(rows) >= 5:
            try:
                est["fit"] = single_pole_fit(rows, self.cfg.single)
            except Exception:
                pass
        self.emit("estimate", est)
        return est

    # ── run ─────────────────────────────────────────────────────
    def run(self):
        try:
            if self.mode == "bias":
                self.bias_setup()
                self.emit("done", None)
            elif isinstance(self.mode, tuple) and self.mode[0] == "one":
                self.bias_setup()
                r = self.bench.measure(float(self.mode[1]))
                r.update(stage="single", n=0)
                self.emit("one", r)
                self.emit("done", None)
            else:
                self.sweep()
        except Stopped:
            self.emit("stopped", None)
        except Exception as exc:
            self.emit("error", f"{type(exc).__name__}: {exc}")
        finally:
            try:
                self.bench.idle()
            except Exception as exc:
                self.log(f"could not return AO{self.cfg.ao_ch} to {self.cfg.v_bias} V: {exc}")

    def sweep(self):
        c = self.cfg
        self.log("Stage 0: bias from the station DACs")
        self.bias_setup()
        if c.dc_sweep:
            self.log("DC transfer sweep (bias DAC moves IN+ by ±40 mV)...")
            self.dc_transfer()
            self.bias_setup()

        self.emit("stage", "passband")
        self.log("Stage 1: passband")
        for f in c.passband_hz:
            self.measure(float(f), "passband")
        self.g0 = float(np.mean([r["gain_db"] for r in self.rows]))
        self.target = self.g0 - 3.0
        self.log(f"passband gain {self.g0:.3f} dB ({10 ** (self.g0 / 20):.2f} V/V, nominal {c.g_nominal:.0f}); "
                 f"target {self.target:.3f} dB")
        self.emit("target", (self.g0, self.target))

        self.emit("stage", "coarse")
        self.log("Stage 2: coarse log sweep")
        for f in np.geomspace(c.coarse_start, c.coarse_stop, c.coarse_n):
            self.measure(float(f), "coarse")

        self.emit("stage", "bracket")
        lo, hi, found = bracket(self.rows, self.target, (c.coarse_start, c.coarse_stop))
        full = (min(c.passband_hz[0], c.coarse_start), c.coarse_stop)
        if c.refiner != "two_phase" and c.adaptive_range == "full":
            lo, hi = full
        self.lo, self.hi = lo, hi
        self.log(f"Stage 3: -3 dB crossing {'between' if found else 'not bracketed; searching'} {lo:.0f} and {hi:.0f} Hz"
                 + ("  (adaptive range: full sweep)" if c.adaptive_range == "full" else ""))
        self.emit("bracket", (lo, hi))

        if c.refiner == "two_phase":
            elo, ehi = full if c.explore_range == "full" else (lo, hi)
            self.emit("stage", "explore")
            self.emit("bracket", (elo, ehi))
            self.log(f"Stage 4a: explore, {phase_text(c, 'explore')}, {c.explore_n} points, {elo:.0f}-{ehi:.0f} Hz")
            self.adaptive_loop("explore", "explore", elo, ehi, c.explore_n)
            flo, fhi, ok = bracket(self.rows, self.target, (lo, hi))
            self.emit("stage", "focus")
            self.emit("bracket", (flo, fhi))
            self.log(f"Stage 4b: -3 dB focus, {PHASE_TEXT['focus']}, {c.focus_n} points, {flo:.0f}-{fhi:.0f} Hz"
                     + ("" if ok else " (no crossing in the points yet: previous bracket)"))
            self.adaptive_loop("focus", "focus", flo, fhi, c.focus_n)
        else:
            self.emit("stage", "adaptive")
            self.log(f"Stage 4: adaptive refinement, {REFINERS.get(c.refiner, c.refiner)}, {c.bo_n} measurements")
            if c.refiner == "ax":
                self.refine_ax(lo, hi)
            else:
                self.adaptive_loop("combined" if c.refiner == "poster" else "target", "adaptive", lo, hi, c.bo_n)

        self.emit("stage", "analysis")
        self.log("Stage 5: analysis")
        g_fit, fp, tau = single_pole_fit(self.rows, c.single)
        remove_delay(self.rows, tau)
        est = self.estimate(final=True) or {}
        f3 = est.get("f3", (math.nan,) * 3)
        self.summary = dict(dut=c.dut, g0_db=self.g0, target_db=self.target, f3db_hz=f3[0], f3db_lo=f3[1],
                            f3db_hi=f3[2], fp_hz=fp, gain_fit=g_fit, gbw_hz=g_fit * fp, delay_us=tau * 1e6,
                            n=len(self.rows), refiner=REFINERS.get(c.refiner, c.refiner), lam=c.lam,
                            gamma=c.gamma if c.refiner in ("poster", "two_phase") else 0.0,
                            explore_n=c.explore_n if c.refiner == "two_phase" else 0,
                            explore_form=c.explore_form if c.refiner == "two_phase" else "",
                            focus_n=c.focus_n if c.refiner == "two_phase" else 0,
                            mode="AO commanded input" if c.single else "measured input",
                            duration_s=time.perf_counter() - self.t_start)
        self.log(f"f-3dB = {f3[0] / 1e3:.3f} kHz  (95%: {f3[1] / 1e3:.3f} - {f3[2] / 1e3:.3f} kHz) "
                 f"from {len(self.rows)} measurements")
        self.log(f"single-pole fit: G = {g_fit:.2f} V/V, f_p = {fp / 1e3:.3f} kHz  ->  GBW = {g_fit * fp / 1e6:.3f} MHz "
                 f"(datasheet {c.gbw_datasheet / 1e6:g} MHz)")
        if c.single:
            self.log(f"single-channel mode: ADC timing offset {tau * 1e6:.2f} us fitted and removed from the phase")
        self.emit("phase", [r["phase_deg"] for r in self.rows])

        if c.dense:
            self.emit("stage", "dense")
            self.log(f"Dense reference sweep ({c.dense_n} points)...")
            dense = []
            for f in np.geomspace(min(c.passband_hz[0], c.coarse_start), c.coarse_stop, c.dense_n):
                self._check()
                d = self.bench.measure(float(f))
                d["phase_deg"] = wrap(d["phase_raw_deg"] - 360.0 * d["frequency_hz"] * tau)
                dense.append(d)
                self.emit("dense", list(dense))
            self.dense = dense
        self.emit("done", self.summary)

    def adaptive_loop(self, mode, stage, lo, hi, n):
        for _ in range(n):
            self._check()
            acq = acquisition(self.rows, self.target, lo, hi, self.cfg, mode)
            self.emit("acq", acq)
            self.measure(acq["next_hz"], stage)

    def refine_ax(self, lo, hi):
        """Ax / BoTorch: minimise (gain - target)^2 over log10(f)."""
        from ax.api.client import Client
        from ax.api.configs import RangeParameterConfig
        target = self.target
        client = Client()
        client.configure_experiment(name=f"{self.cfg.dut}_{datetime.now():%H%M%S}", parameters=[
            RangeParameterConfig(name="log10_frequency", parameter_type="float",
                                 bounds=(float(np.log10(lo)), float(np.log10(hi))))])
        client.configure_optimization(objective="-1 * target_loss")
        for r in self.rows:
            if lo <= r["frequency_hz"] <= hi:
                idx = client.attach_trial(parameters={"log10_frequency": float(np.log10(r["frequency_hz"]))})
                client.complete_trial(trial_index=idx, raw_data={"target_loss": float((r["gain_db"] - target) ** 2)})
        for _ in range(self.cfg.bo_n):
            self._check()
            trials = client.get_next_trials(max_trials=1)
            if not trials:
                break
            idx, params = next(iter(trials.items()))
            f = 10 ** float(params["log10_frequency"])
            self.emit("acq", dict(next_hz=f))
            r = self.measure(f, "adaptive")
            client.complete_trial(trial_index=idx, raw_data={"target_loss": float((r["gain_db"] - target) ** 2)})


# ════════════════════════════════════════════════════════════════
# Saving
# ════════════════════════════════════════════════════════════════

CSV_KEYS = ["n", "stage", "frequency_hz", "gain_db", "gain_vv", "phase_deg", "phase_raw_deg", "amp_in_v",
            "amp_out_v", "dc_out_v", "out_min_v", "out_max_v", "r2_in", "r2_out", "t_s"]


def save_csv(rows, summary, cfg, path):
    with open(path, "w", newline="", encoding="utf-8-sig") as f:
        f.write(f"# {cfg.dut} Bode: " + "; ".join(f"{k}={v:.6g}" if isinstance(v, float) else f"{k}={v}"
                                                for k, v in (summary or {}).items()) + "\n")
        f.write("# settings: " + "; ".join(f"{k}={v}" for k, v in cfg.to_dict().items()) + "\n")
        w = csv.DictWriter(f, fieldnames=CSV_KEYS, extrasaction="ignore")
        w.writeheader()
        w.writerows(rows)


def save_plot(rows, dense, dc_rows, summary, cfg, path):
    """The report figure, drawn without pyplot (safe from any thread)."""
    from matplotlib.backends.backend_agg import FigureCanvasAgg
    from matplotlib.figure import Figure
    s = summary
    colors = {"passband": "#7f7f7f", "coarse": "#1f77b4", "explore": "#17becf", "focus": "#ff7f0e",
              "adaptive": "#ff7f0e"}
    ncol = 2 if dc_rows is not None else 1
    fig = Figure(figsize=(13 if ncol == 2 else 9.5, 9))
    FigureCanvasAgg(fig)
    gs = fig.add_gridspec(3, ncol, height_ratios=[3, 2, 1.3], width_ratios=[2.2, 1] if ncol == 2 else [1],
                          hspace=0.12, wspace=0.22)
    axg = fig.add_subplot(gs[0, 0])
    axp = fig.add_subplot(gs[1, 0], sharex=axg)
    axh = fig.add_subplot(gs[2, 0], sharex=axg)
    f_lo = min(r["frequency_hz"] for r in rows)
    f_hi = max(r["frequency_hz"] for r in rows)
    u = np.linspace(np.log10(f_lo), np.log10(f_hi), 300)
    mean, sd, _ = f3db_posterior(rows, None, u)
    fg = 10 ** u
    fp_model = s["gain_fit"] / (1 + 1j * fg / s["fp_hz"])
    if dense:
        axg.plot([d["frequency_hz"] for d in dense], [d["gain_db"] for d in dense], "-", color="#cccccc", lw=4,
                 label=f"dense sweep ({len(dense)} pts)", zorder=1)
        axp.plot([d["frequency_hz"] for d in dense], [d["phase_deg"] for d in dense], "-", color="#cccccc", lw=4,
                 zorder=1)
    axg.fill_between(fg, mean - 1.96 * sd, mean + 1.96 * sd, color="#ff7f0e", alpha=0.15, label="GP 95% band")
    axg.plot(fg, mean, color="#ff7f0e", lw=1.5, label="GP mean")
    axg.plot(fg, 20 * np.log10(np.abs(fp_model)), ":", color="k", lw=1.3, label="single-pole fit")
    axp.plot(fg, np.degrees(np.angle(fp_model)), ":", color="k", lw=1.3)
    for stage, col in colors.items():
        sel = [r for r in rows if r["stage"] == stage]
        if sel:
            axg.plot([r["frequency_hz"] for r in sel], [r["gain_db"] for r in sel], "o", color=col, ms=6,
                     mec="white", mew=0.8, label=f"{stage} ({len(sel)})", zorder=5)
            axp.plot([r["frequency_hz"] for r in sel], [r["phase_deg"] for r in sel], "o", color=col, ms=5,
                     mec="white", mew=0.8, zorder=5)
    axg.axhline(s["target_db"], color="#d62728", ls="--", lw=1)
    axg.text(fg[0] * 1.1, s["target_db"] - 1.2, f"target G0 - 3 dB = {s['target_db']:.2f} dB", color="#d62728",
             fontsize=9, va="top")
    has_f3 = math.isfinite(s["f3db_hz"])
    for ax in (axg, axp):
        if has_f3:
            ax.axvspan(s["f3db_lo"], s["f3db_hi"], color="#d62728", alpha=0.12)
            ax.axvline(s["f3db_hz"], color="#d62728", lw=1)
    axg.set_xscale("log")
    axg.set_ylabel("Gain (dB)")
    axp.set_ylabel("Phase (deg)")
    axp.axhline(-45, color="#999999", lw=0.8, ls="--")
    axg.legend(loc="lower left", fontsize=8, ncol=2)
    f3txt = (f"f-3dB = {s['f3db_hz'] / 1e3:.2f} kHz (95% {s['f3db_lo'] / 1e3:.2f}-{s['f3db_hi'] / 1e3:.2f} kHz)"
             if has_f3 else "f-3dB: no crossing found")
    title = (f"{cfg.dut} non-inverting, G = 1 + R2/R1 = {cfg.g_nominal:.0f}\n"
             f"{f3txt} from {s['n']} measurements ({s['refiner']}),  GBW = {s['gbw_hz'] / 1e6:.2f} MHz"
             + (f"\nAO{cfg.ao_ch} drive, OUT on ai{cfg.ai_out} only; phase: {s['delay_us']:.2f} us ADC offset removed"
                if cfg.single else f"\nAO{cfg.ao_ch} drive, input on ai{cfg.ai_in}, OUT on ai{cfg.ai_out}"))
    axg.set_title(title, fontsize=11)
    for r in rows:
        axh.plot(r["frequency_hz"], r["n"], "o", color=colors.get(r["stage"], "k"), ms=5)
    if has_f3:
        axh.axvline(s["f3db_hz"], color="#d62728", lw=1)
    axh.set_ylabel("measurement #")
    axh.set_xlabel("Frequency (Hz)")
    axh.invert_yaxis()
    for ax in (axg, axp, axh):
        ax.grid(True, which="both", alpha=0.25)
    for ax in (axg, axp):
        for lab in ax.get_xticklabels():
            lab.set_visible(False)
    if dc_rows is not None and len(dc_rows) > 3:
        axd = fig.add_subplot(gs[:, 1])
        dx, dy = dc_rows[:, 0] * 1e3, dc_rows[:, 1]
        lin = (dy > 0.5) & (dy < 4.5)
        axd.plot(dx, dy, "o-", color="#2ca02c", ms=3, lw=1)
        ttl = "DC transfer"
        if lin.sum() >= 2:
            k, b = np.polyfit(dx[lin] / 1e3, dy[lin], 1)
            axd.plot(dx[lin], k * dx[lin] / 1e3 + b, "k:", lw=1.2)
            ttl = f"DC transfer: slope {k:.1f} V/V"
        axd.set_xlabel("IN+ - bias (mV)")
        axd.set_ylabel("OUT (V)")
        axd.set_title(f"{ttl}\nswing {dy.min():.2f} - {dy.max():.2f} V", fontsize=11)
        axd.grid(True, alpha=0.25)
    fig.savefig(path, dpi=150, bbox_inches="tight")
