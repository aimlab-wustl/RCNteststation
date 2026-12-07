---
id: sourcemeter
title: SourceMeter (SMU)
sidebar_label: SourceMeter (SMU)
sidebar_position: 6
---

# External Instruments -- SourceMeter (SMU)

## Overview

The SourceMeter sources a voltage and measures current, or sources a current and measures
voltage. The limit caps the measured value, for example at most 1 mA while sourcing 1 V.

## Supported Models

| Brand | Models |
|-------|--------|
| Keithley | 2450, 2460, 2461, 2470, 2400 series |

## Python API (`smu.py`)

```python
import numpy as np
import instruments as inst

smu = inst.connect("smu")

smu.source_voltage(1.0, current_limit=1e-3)    # 1 V, 1 mA limit, output on
i = smu.read()                         # measured current, A
smu.set_level(2.0)                     # change to 2 V

smu.source_current(1e-6, voltage_limit=5)      # 1 uA, 5 V limit
v = smu.read()                         # measured voltage, V

# I-V sweep, output off at the end
v, i = smu.iv_sweep(np.linspace(0, 1, 21), current_limit=1e-3)

smu.output(False)
```
