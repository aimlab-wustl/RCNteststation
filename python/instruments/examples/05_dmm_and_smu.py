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
"""Multimeter readings and a SourceMeter I-V sweep.

    python 05_dmm_and_smu.py          (put a resistor on the SMU, e.g. 10 kOhm)
"""

import numpy as np
import matplotlib.pyplot as plt

from _common import inst, show_or_save

bench = inst.initialize(kinds=("dmm", "smu"))

if bench.dmm:
    dmm = bench.dmm
    print("DC voltage:", dmm.measure_vdc(), "V")
    print("DC voltage, 10 V range, 10 PLC:", dmm.measure_vdc(range=10, nplc=10), "V")
    dmm.configure("vdc", nplc=1)
    mean, std = dmm.average(20)
    print(f"20 readings: {mean:.6f} V +- {std * 1e6:.1f} uV")
    print("2-wire resistance:", dmm.measure_resistance(), "ohm")

if bench.smu:
    v, i = bench.smu.iv_sweep(np.linspace(-1, 1, 21), current_limit=1e-3)
    r = 1 / np.polyfit(v, i, 1)[0]
    print(f"I-V slope -> R = {r:.1f} ohm")
    fig, ax = plt.subplots(figsize=(6, 4))
    ax.plot(v, i * 1e6, "o-")
    ax.set_xlabel("V (V)")
    ax.set_ylabel("I (uA)")
    ax.set_title(f"I-V sweep, R = {r:.1f} ohm")
    ax.grid(True, alpha=0.3)
    show_or_save(fig, "iv_sweep.png")
bench.close()
