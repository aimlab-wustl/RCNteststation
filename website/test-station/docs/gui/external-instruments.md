---
id: external-instruments
title: External Instruments Window
sidebar_label: External Instruments
sidebar_position: 2
---

# Station GUI -- External Instruments

## Overview

The External instruments button in the main window finds the connected bench
instruments, connects them, and opens one tab per instrument. It uses the
[instrument library](../instruments/instruments-overview), so every supported brand works.

![Oscilloscope tab](/img/gui/instruments_scope.png)

## Tabs

| Instrument | Function |
|------------|----------|
| Oscilloscope | Run, stop, single, autoset; channel, timebase, trigger, and acquisition settings; four measurements; live waveform; save CSV |
| Function generator | Waveform, frequency, amplitude, offset, load; output on/off |
| Multimeter | Function, range, NPLC; single or continuous readings with mean, std, min, max; trend plot |
| Power supply, SMU | Listed only |

![Function generator tab](/img/gui/instruments_afg.png)

## Notes

- Scope measurements and multimeter readings can be added to the main window plot.
- All outputs 0 V in the main window also turns off the function generator.
- Instruments stay connected when the window is closed. Disconnect all releases them for
  other scripts.
- For a LAN instrument, enter its address (for example `TCPIP0::192.168.1.20::INSTR`) and
  press Add + scan.
