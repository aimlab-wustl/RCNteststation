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
# ============================================================
# instruments/__init__.py
# External bench instruments over VISA (USB / LAN / GPIB): oscilloscopes, function generators,
# multimeters, power supplies and SourceMeters from Tektronix, Keysight, Rigol, Siglent, Keithley.
# Sits next to hardware/ (the station itself: NI DAQ, STM32, DACs, ADC, TIA).
# ============================================================
"""
    import instruments as inst

    inst.detect()                       # list what is connected and what it is
    bench = inst.initialize()           # open + initialize everything known
    afg, scope = bench.afg, bench.scope

    afg = inst.connect("afg")           # or open one: by kind, model or VISA address
    afg.sine(1e3, vpp=1.0)              # 1 kHz, 1 Vpp
    t, v = scope.read_waveform(1)
    inst.close_all()

Every scope has the same functions (Scope), every generator the same (FunctionGenerator), and so
on; detect() picks the brand driver from *IDN?.
"""

from .core import (KIND_NAMES, Bench, GenericInstrument, Instrument, InstrumentError, InstrumentInfo,  # noqa: F401
                   close_all, connect, detect, initialize, list_resources, make_driver, number,
                   open_resource_manager, parse_idn, save_waveforms, scan)
from .units import fmt_si, parse_si  # noqa: F401
from .scope import Scope  # noqa: F401
from .afg import FunctionGenerator  # noqa: F401
from .dmm import Multimeter  # noqa: F401
from .psu import PowerSupply  # noqa: F401
from .smu import SMU  # noqa: F401
from .tektronix import TekAFG, TekPSU, TekScope, TekScopeNew, TekScopeOld  # noqa: F401
from .keysight import KeysightAFG, KeysightPSU, KeysightScope  # noqa: F401
from .rigol import RigolAFG, RigolPSU, RigolScope  # noqa: F401
from .siglent import SiglentAFG, SiglentPSU, SiglentScope, SiglentScopeOld  # noqa: F401
from .keithley import Keithley2400, KeithleyDMM, KeithleyPSU, KeithleySMU  # noqa: F401

__all__ = [
    "detect", "initialize", "connect", "close_all", "list_resources",
    "Bench", "Instrument", "InstrumentError", "InstrumentInfo", "GenericInstrument",
    "Scope", "FunctionGenerator", "Multimeter", "PowerSupply", "SMU",
    "save_waveforms", "parse_si", "fmt_si", "KIND_NAMES",
]
