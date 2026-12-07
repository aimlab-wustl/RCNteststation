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
"""Set up the scope, capture CH1 and CH2 in one acquisition, measure, save CSV + plot + screenshot.
Feed CH1 with a signal (e.g. the AFG: afg.sine(1e3, 1.0)).

    python 03_oscilloscope_capture.py
"""

import os

import matplotlib.pyplot as plt

from _common import RESULTS, inst, show_or_save

scope = inst.connect("scope")

scope.channel(1, scale=0.2, coupling="DC")            # 0.2 V/div
scope.channel(2, scale=0.2, coupling="DC")
scope.timebase(scale=200e-6)                          # 200 us/div -> 2 ms on screen
scope.trigger(source=1, level=0.0, slope="rise", mode="auto")
scope.acquisition("sample")

waves = scope.capture([1, 2], single=True)            # {1: (t, v), 2: (t, v)}
for ch in (1, 2):
    m = scope.measure_all(ch, kinds=("freq", "pk2pk", "mean", "rms"))
    print(f"CH{ch}: " + ", ".join(f"{k} {inst.fmt_si(v, scope.unit_of(k))}" for k, v in m.items()))
print("phase CH1 -> CH2:", scope.measure("phase", 1, 2), "deg")

inst.save_waveforms(os.path.join(RESULTS, "scope_capture.csv"), waves, header=scope.idn())
scope.screenshot(os.path.join(RESULTS, "scope_screen.png"))
scope.run()

fig, ax = plt.subplots(figsize=(8, 4))
for ch, (t, v) in waves.items():
    ax.plot(t * 1e3, v, label=f"CH{ch}")
ax.set_xlabel("Time (ms)")
ax.set_ylabel("Voltage (V)")
ax.grid(True, alpha=0.3)
ax.legend()
show_or_save(fig, "scope_capture.png")
inst.close_all()
