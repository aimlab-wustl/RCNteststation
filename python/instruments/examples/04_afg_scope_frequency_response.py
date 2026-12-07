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
"""Frequency response with the AFG and the scope: AFG -> DUT input and scope CH1,
DUT output -> scope CH2. For each frequency: set the AFG, rescale the time base, measure the
amplitudes and phase on the scope.

    python 04_afg_scope_frequency_response.py
"""

import numpy as np
import matplotlib.pyplot as plt

from _common import inst, show_or_save

afg, scope = inst.connect("afg"), inst.connect("scope")
VPP = 1.0
freqs = np.geomspace(100, 20e3, 15)

afg.sine(freqs[0], vpp=VPP)
for ch in (1, 2):
    scope.channel(ch, scale=VPP / 6, coupling="DC")
scope.trigger(source=1, level=0.0, mode="auto")

rows = []
for f in freqs:
    afg.set_frequency(f)
    scope.timebase(scale=2.5 / f / 10)                   # about 2.5 periods on screen
    a_in, a_out = scope.measure("amplitude", 1), scope.measure("amplitude", 2)
    if a_out and a_out < 0.25 * VPP:                     # zoom CH2 in as the output shrinks
        scope.channel(2, scale=max(a_out / 6, 1e-3))
        a_out = scope.measure("amplitude", 2)
    ph = scope.measure("phase", 1, 2)
    gain = 20 * np.log10(a_out / a_in) if a_in and a_out else np.nan
    rows.append((f, gain, ph if ph is not None else np.nan))
    print(f"{f:9.1f} Hz   gain {gain:7.2f} dB   phase {rows[-1][2]:7.1f} deg")
afg.output(False)

f, g, p = np.array(rows).T
fig, (a1, a2) = plt.subplots(2, 1, sharex=True, figsize=(7, 6))
a1.semilogx(f, g, "o-")
a1.set_ylabel("Gain (dB)")
a2.semilogx(f, p, "o-")
a2.set_ylabel("Phase (deg, as the scope reports it)")
a2.set_xlabel("Frequency (Hz)")
for a in (a1, a2):
    a.grid(True, which="both", alpha=0.3)
show_or_save(fig, "frequency_response.png")
inst.close_all()
