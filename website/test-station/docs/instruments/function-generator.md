---
id: function-generator
title: Function Generator
sidebar_label: Function Generator
sidebar_position: 3
---

# External Instruments -- Function Generator

## Overview

The function generator provides the AC stimulus: sine sweeps for Bode and AC PSRR tests,
square and pulse waveforms for step response, and arbitrary waveforms. Amplitude is in Vpp.
The load is set to High Z when the generator is initialized; use `set_load(50)` when the
output drives a 50 Ω load.

## Supported Models

| Brand | Models |
|-------|--------|
| Tektronix | AFG1000, AFG2000, AFG3000, AFG31000 |
| Keysight | 33500B, 33600A, EDU33210, 33210A/33220A/33250A |
| Rigol | DG800-DG5000 |
| Siglent | SDG800-SDG6000X |

## Python API (`afg.py`)

```python
import instruments as inst

afg = inst.connect("afg")

# Waveforms (output turns on)
afg.sine(1e3, vpp=1.0, offset=0.0)     # 1 kHz, 1 Vpp
afg.square(1e3, 2.0, duty=50)
afg.ramp(500, 1.0, symmetry=20)
afg.triangle(500, 1.0)
afg.pulse(1e3, 3.3, offset=1.65, width=50e-6)
afg.noise(0.5)
afg.dc(1.5)
afg.arbitrary(samples, frequency=100, vpp=2.0)   # one period of samples

# Burst and timed output
afg.sine(1e3, 1.0, cycles=5)           # 5 cycles once
afg.sine(1e3, 1.0, cycles=5, interval=0.01)      # 5 cycles every 10 ms
afg.sine(1e3, 1.0, duration=2.0)       # on for 2 s, then off

# Frequency sweep
afg.sweep(100, 10e3, time=1.0, spacing="log")
afg.sweep_off()

# Change one setting
afg.set_frequency(2e3)
afg.set_amplitude(0.5)
afg.set_offset(0.1)
afg.set_phase(90)
afg.set_load("highz")                  # or 50

# Output
afg.output(True)
afg.output(False)
afg.all_off()                          # all channels off

# Channel 2 on a two-channel generator
afg.sine(1e3, 1.0, channel=2)
```
