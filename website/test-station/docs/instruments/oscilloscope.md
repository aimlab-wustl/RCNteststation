---
id: oscilloscope
title: Oscilloscope
sidebar_label: Oscilloscope
sidebar_position: 2
---

# External Instruments -- Oscilloscope

## Overview

The oscilloscope captures signals that are too fast for the on-board ADCs, such as step
responses and AC sweeps. Waveforms are read back as numpy arrays, and the scope's own
measurements (frequency, peak-to-peak, phase, and others) are read as numbers.

## Supported Models

| Brand | Models |
|-------|--------|
| Tektronix | MDO3000/4000, MSO/DPO2000-4000, 3 Series MDO, TBS1000C/2000, 2 Series MSO, 4/5/6 Series MSO, TDS1000/2000/3000, TBS1000(B) |
| Keysight | InfiniiVision X-Series (EDUX1052, DSOX1000-4000) |
| Rigol | DS1000Z, DS2000, MSO5000, DS/MSO7000, MSO8000, DHO800-4000 |
| Siglent | SDS800X HD, SDS1000X HD, SDS2000X Plus/HD, SDS3000X HD, SDS5000X, SDS6000, SDS1000X-E, SDS1000X, SDS2000X-E |

## Python API (`scope.py`)

```python
import instruments as inst

scope = inst.connect("scope")

# Run control
scope.run()
scope.stop()
scope.single()                         # one acquisition, wait for trigger
scope.autoset()

# Channel 1: 0.5 V/div, DC coupling, 10x probe, 20 MHz bandwidth limit
scope.channel(1, scale=0.5, coupling="DC", probe=10, bandwidth="20M")

# Timebase: 200 us/div, 10k points
scope.timebase(scale=200e-6, record_length=10_000)

# Edge trigger on CH1, 0 V, rising, auto mode
scope.trigger(source=1, level=0.0, slope="rise", mode="auto")
scope.trigger_level_50()               # trigger level at 50%

# Acquisition: "sample", "average", "hires", "peak"
scope.acquisition("average", averages=16)

# Measurements (None if no value)
f = scope.measure("freq", 1)           # Hz
vpp = scope.measure("pk2pk", 1)        # V
ph = scope.measure("phase", 1, 2)      # degrees, between CH1 and CH2
values = scope.measure_all(1)          # freq, pk2pk, amplitude, mean, rms

# Waveforms
t, v = scope.read_waveform(1)          # numpy arrays, s and V
waves = scope.capture([1, 2], single=True)   # CH1 and CH2 from one acquisition
scope.save_capture("capture.csv", waves)

scope.screenshot("screen.png")         # save the scope screen
```

Measurement names: `freq`, `period`, `pk2pk`, `amplitude`, `mean`, `rms`, `crms`, `max`,
`min`, `high`, `low`, `rise`, `fall`, `pduty`, `nduty`, `pwidth`, `nwidth`, `povershoot`,
`novershoot`, `phase`, `delay`.
