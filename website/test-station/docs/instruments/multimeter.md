---
id: multimeter
title: Multimeter
sidebar_label: Multimeter
sidebar_position: 4
---

# External Instruments -- Multimeter

## Overview

The multimeter reads DC and AC voltage, current, resistance, and frequency. `nplc` sets
the integration time in power-line cycles: a higher value gives a lower-noise reading but
takes longer.

## Supported Models

| Brand | Models |
|-------|--------|
| Keithley | DMM6500, DAQ6510, DMM7510, 2000, 2001, 2010, 2100, 2110 |
| Keysight | 34401A, 3441x, 3446x, 3447x, EDU34450A |
| Siglent | SDM3045X, SDM3055, SDM3065X |
| Tektronix | DMM4040, DMM4050 |
| Fluke | 8845A, 8846A |

## Python API (`dmm.py`)

```python
import instruments as inst

dmm = inst.connect("dmm")

# Single readings
v = dmm.measure_vdc()                  # auto range
v = dmm.measure_vdc(range=10, nplc=10) # 10 V range, 10 PLC
v = dmm.measure_vac()
i = dmm.measure_idc()
i = dmm.measure_iac()
r = dmm.measure_resistance()           # 2-wire
r = dmm.measure_resistance(four_wire=True)
f = dmm.measure_frequency()

# Configure once, then read
dmm.configure("vdc", range="AUTO", nplc=1)
v = dmm.read()
x = dmm.read_many(100)                 # numpy array of 100 readings
mean, std = dmm.average(50)            # mean and standard deviation
```
