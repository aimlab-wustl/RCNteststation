---
id: instruments-overview
title: External Instruments
sidebar_label: Overview
sidebar_position: 1
---

# External Instruments

## Overview

Bench instruments are controlled with the `instruments` package in `python/instruments/`.
Each instrument type has one set of functions, and the same functions work for every
supported brand. Instruments are found over USB, LAN, or GPIB through PyVISA.

![Instrument library structure](/img/instruments/instruments_library.svg)

## Supported Instruments

| Type | Class | Brands |
|------|-------|--------|
| [Oscilloscope](./oscilloscope) | `Scope` | Tektronix, Keysight, Rigol, Siglent |
| [Function generator](./function-generator) | `FunctionGenerator` | Tektronix, Keysight, Rigol, Siglent |
| [Multimeter](./multimeter) | `Multimeter` | Keithley, Keysight, Siglent, Tektronix, Fluke |
| [Power supply](./power-supply) | `PowerSupply` | Keysight, Rigol, Siglent, Keithley, Tektronix |
| [SourceMeter](./sourcemeter) | `SMU` | Keithley |

## Setup

```bash
pip install pyvisa numpy
```

A VISA library is also needed: NI-VISA, Keysight IO Libraries, or TekVISA. Without one,
install `pyvisa-py pyusb` instead. Keithley 2450, DAQ6510, DMM6500, and DMM7510 must use
the default command set (Menu → System → Settings → Command Set: SCPI).

To list the connected instruments, run from the `python/` folder:

```bash
python -m instruments
```

```text
Found 2 VISA instrument(s) via NI-VISA:
   #  kind                maker                  model        driver             address
   0  Oscilloscope        Tektronix              MDO3024      TekScope           USB0::0x0699::0x0408::C024161::INSTR
   1  Function generator  Tektronix              AFG2021      TekAFG             USB0::0x0699::0x0349::C012031::INSTR
```

## Python API

```python
import instruments as inst

inst.detect()                          # print all connected instruments

bench = inst.initialize()              # open and initialize all instruments
scope = bench.scope                    # None if not connected
afg = bench.afg
bench.close()                          # close all

scope = inst.connect("scope")          # open one: scope, afg, dmm, psu, smu
scope = inst.connect("MDO3024")        # by model
dmm = inst.connect("USB0::0x05E6::0x6510::04385591::INSTR")   # by VISA address
scope.close()
```

`initialize()` turns function generator outputs off and sets their load to High Z.
Power supply outputs are not changed.

The instrument library was developed during the ESE 4970 capstone project, mainly by
Kaiyuan (Sam) Kang, together with Alson Yau and Simon He.
