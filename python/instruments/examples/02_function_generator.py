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
"""Tour of the function generator functions (same calls on a Tektronix, Keysight, Rigol or
Siglent generator). Watch the output on a scope. Each step waits for Enter; add --auto to run
straight through.

    python 02_function_generator.py [--auto]
"""

import sys

import numpy as np

from _common import inst

AUTO = "--auto" in sys.argv


def step(text):
    print("\n" + text)
    if not AUTO:
        input("  Enter = next ")


afg = inst.connect("afg")                # outputs off, load High Z (amplitude = what a scope sees)
print(afg, "channels:", afg.channels)

afg.sine(1e3, vpp=1.0)                   # 1 kHz, 1 Vpp, 0 V offset, output on
step("Sine 1 kHz, 1 Vpp")

afg.square(10e3, vpp=2.0, offset=1.0)    # 0 V to 2 V, 50 % duty
step("Square 10 kHz, 0-2 V")

afg.ramp(500, vpp=1.0, symmetry=100)     # sawtooth
step("Ramp 500 Hz, sawtooth")

afg.triangle(2e3, vpp=1.0)
step("Triangle 2 kHz")

afg.pulse(1e3, vpp=3.3, offset=1.65, width=100e-6)    # 0-3.3 V logic pulse, 100 us wide
step("Pulse 1 kHz, 0-3.3 V, 100 us wide")

afg.sine(5e3, vpp=1.0, phase=90)
step("Sine with a 90 degree phase")

afg.sine(1e3, vpp=1.0, cycles=5)         # one burst of 5 cycles now
step("One burst of 5 cycles (single shot)")

afg.sine(1e3, vpp=1.0, cycles=3, interval=0.01)       # 3 cycles every 10 ms
step("3 cycles every 10 ms")

afg.sine(2e3, vpp=1.0, duration=1.0)     # on for 1 s, then off
step("Played 2 kHz for 1 s (output is off again)")

t = np.linspace(0, 1, 1000, endpoint=False)
samples = np.sin(2 * np.pi * t) * np.exp(-4 * t)                 # decaying sine, one period
afg.arbitrary(samples, frequency=200, vpp=2.0)
step("Arbitrary waveform (decaying sine, 1000 points) at 200 Hz")

afg.sine(1e3, vpp=1.0)
afg.sweep(100, 10e3, time=1.0, spacing="log")
step("Log sweep 100 Hz -> 10 kHz every 1 s")
afg.sweep_off()

afg.dc(1.5)
step("DC 1.5 V")

afg.set_load(50)                         # if you terminate with 50 ohm
afg.set_load("highz")
afg.output(False)
inst.close_all()
print("Done.")
