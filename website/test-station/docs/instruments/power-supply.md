---
id: power-supply
title: Power Supply
sidebar_label: Power Supply
sidebar_position: 5
---

# External Instruments -- Power Supply

## Overview

The power supply sets the DUT supply voltage and current limit and reads back the output
voltage and current. Outputs are numbered from 1. Power supply outputs are not changed
when the instrument is connected.

## Supported Models

| Brand | Models | Outputs |
|-------|--------|---------|
| Keysight | E36300 series, EDU36311A, E3631A, E364x | 1-3 |
| Rigol | DP700, DP800, DP900 | 1-3 |
| Siglent | SPD3303X, SPD1000X | 1-2 |
| Keithley | 2220, 2230, 2231A | 2-3 |
| Tektronix | PWS2000, PWS4000 | 1 |

## Python API (`psu.py`)

```python
import instruments as inst

psu = inst.connect("psu")

psu.set(5.0, current=0.1, channel=1, on=True)   # CH1: 5 V, 100 mA limit, on
psu.set_voltage(3.3, 2)                # CH2 voltage
psu.set_current(0.05, 2)               # CH2 current limit

psu.output(True, 1)                    # CH1 on
psu.output(False, 1)                   # CH1 off
psu.all_off()                          # all outputs off

v = psu.measure_voltage(1)             # V
i = psu.measure_current(1)             # A
p = psu.measure_power(1)               # W
```
