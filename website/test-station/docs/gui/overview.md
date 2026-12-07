---
id: gui-overview
title: Station GUI
sidebar_label: Overview
sidebar_position: 1
---

# Station GUI

## Overview

The Station GUI (`python/station_gui/`) controls the test station from one window. It sets
the DAC80508 and NI AO outputs, plots the ADC, TIA, and NI AI channels live, and reads and
writes the digital I/O. The external instruments and the Bode sweep open from the same
window.

![Station GUI main window](/img/gui/station_gui_main.png)

## Run

```bash
cd python/station_gui
python run_station_gui.py
```

## Main Window

| Area | Function |
|------|----------|
| Connect | STM32 (COM port) and NI USB-6212 (Dev1) |
| DAC controller | STM32 or NI DAQ; must match the board jumper |
| Stimulus | DAC80508 (chip 1-5, ch 1-8) or NI AO0-AO1; DC, sine, square, triangle, ramp, or steps |
| Acquisition | ADS131A04 chip 1 and 2 (CH1-CH4), STM32 ADC (PA1-PA4), NI AI0-AI7, TIA current |
| Plot | Live plot of the selected channels; time window, Y range, zoom and pan |
| Digital I/O | STM32 PD pins and NI port0 lines: direction, output, read |
| Save | Plot as PNG, PDF, or SVG; data as CSV |
| All outputs 0 V | Sets all DAC and NI AO outputs to 0 V and turns off the function generator |

The waveform stimulus is written one value per update (for example 50 Hz), so it is only
for slow signals. Use the [function generator](../instruments/function-generator) for AC.

## Digital I/O

![Digital I/O tab](/img/gui/station_gui_digital_io.png)

PD0-PD7 are outputs. PD8, PD9, and PD12-PD15 can be set as inputs or outputs. NI line1-3
are used for the DAC SPI when the NI DAQ is the DAC controller. The direction and voltage
set by the level-translator jumpers on the board must match the GUI.

## Other Windows

| Window | Function |
|--------|----------|
| [External Instruments](./external-instruments) | Connect and control the oscilloscope, function generator, and multimeter |
| [Amplifier Bode](./amplifier-bode) | Adaptive Bode sweep of an op-amp with live plots |

The MOSFET and op-amp tests run as scripts; see [Measurements](../measurements/measurements-overview).
