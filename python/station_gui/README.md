# Station GUI

This is a Tkinter control panel for every stimulus and acquisition channel on the test station. It is built on the existing drivers in `../hardware`: `stm_dac80508`, `dac_dac80508` (the NI path), `ads131a04`, `tia`, `stm_adc`, `stm_dio`, `ai`, `ao` and `dio`. Nothing in `hardware/` or `config.py` is changed.

## Run

```powershell
cd python\station_gui
python run_station_gui.py          # control GUI
python rc_ladder_live.py           # RC ladder demo (the GUI, preset for the ladder)
```

It needs the packages already in `requirements.txt`: numpy, scipy, matplotlib, pyserial and nidaqmx, plus pyvisa (and a VISA library) for the external instruments.

Close any other script that uses the STM32 port (COM4) first. Only one program can hold the port at a time.

## Control GUI

| Area | Controls |
|---|---|
| **Header** | Pick the STM32 COM port and connect. Pick the NI device (`Dev1`) and connect. *DACs to 0 V on connect* sends `DAC_CLEAR`, the same as `initialize()`. |
| **Stimulus** (left) | **DAC80508 controller: STM32 or NI DAQ.** One shunt jumper selects the controller for the whole chain, so this setting applies to every DAC block. Switching it asks you to move the jumper, then rewrites every block's current value through the new path. The NI path bit-bangs SPI on `port0` line1–3 through `hardware/dac_dac80508.py`. Its **ref** setting must match the board: *External ADR4525* only if the 0 Ω is fitted. To add a channel, pick *DAC80508* (chip 1–5, ch 1–8) or *NI AO* (0–1) and press **Add**. Modes: **DC** (value box, arrows or slider), **Sine / Square / Triangle / Ramp** (low, high, period or frequency, duty; the Period and Freq boxes are linked, so typing either one fills in the other) and **Steps** (a list of levels, a dwell time and repeat). **✕** sets that output to 0 V and removes the block. |
| **Acquisition** tab | Tick channels to record: ADS131A04 chip 1/2 CH1–4, STM32 ADC PA1–4, NI ai0–7, and **TIA current I_B**. Each channel can have a name for the legend. The tab also has the ADS OSR per chip, the ADS offset-cal file, and NI AI in **Polled** or **Hardware-timed** mode. |
| **TIA** | Amp B through `hardware/tia.py` and `tia_cal.json`. ADS chip 2 CH4 is converted to µA. The range is B_20K ±100 µA, B_200K ±10 µA or B_2M ±1 µA, and it also sets chip 2 OSR (400 or 4096; the OSR box follows). Current is plotted on a right-hand µA axis. ADS chip 2 CH3 is the raw Amp A output. Amp A has no calibration in `tia.py` yet, so it isn't converted. |
| **Digital I/O** tab | STM32 PD0–PD7 (outputs), plus PD8/9 and PD12–15 (direction selectable). NI `port0` line0–7 (IN/OUT); line1–3 are locked as *SPI* while the DAC controller is NI DAQ. Board DIO direction and level are also set by the translator jumpers, so match them. |
| **Plot** | Time window or *Show all*, auto or fixed Y, an option to give the stimulus its own axis, and *Freeze view* so the toolbar zoom and pan work. Dashed `… set` traces are commanded DAC/AO values. Dotted traces are computed overlays, such as a model. |
| **Save** | **Save plot…** writes PNG, PDF or SVG. **Save data…** writes a CSV in long format with columns `time_s, trace, name, value, unit`. Header lines record the update rate, OSR and each stimulus. |
| **All outputs 0 V** | Zeros the DAC80508 chain through the active controller and both NI AO channels; waveforms stop. On close, the GUI asks whether to do the same. |

## External instruments (over VISA)

Press **External instruments…** in the toolbar. The first time, it scans every VISA resource (USB, LAN, GPIB), asks each one for `*IDN?`, and connects automatically to the instruments it knows. The header then lists what is connected, for example `External: MDO3024 · AFG2021 · DAQ6510`. Serial (ASRL) ports are skipped, so the STM32 COM port is never touched. For a LAN instrument that isn't listed automatically, enter its address (e.g. `TCPIP0::192.168.1.20::INSTR`) and press **Add + scan**.

| Detected as | Models | Tab |
|---|---|---|
| Oscilloscope | Tektronix, Keysight InfiniiVision, Rigol, Siglent (every scope the `instruments` library knows) | Run / Stop / Single / Autoset / Trig 50%; per-channel on, V/div, coupling and position; s/div, record length, edge trigger (source, level, slope, mode), Sample / Average / HiRes; 4 live measurements (freq, period, Pk-Pk, amplitude, mean, RMS, …); **Live** waveform view (reads the shown channels back to back while the scope keeps running, about 20 frames/s over USB, 8-bit transfer), **Read once** / **Single + read** (full 16-bit), a **Scope screen view** (10 × 8 divisions on a dark graticule, V/div, s/div and the measurement values written on it) or a plain volts-vs-time view, and **Save CSV** (CSV + PNG) |
| Function generator | Tektronix AFG, Keysight 33500 / 33600 / EDU33210 / 33220A, Rigol DG, Siglent SDG (1 or 2 channels) | Function (sine, square, ramp, pulse, DC, noise), frequency or period (linked boxes), amplitude (Vpp), offset, load (High Z / 50 Ω), ramp symmetry, pulse duty, **Output ON/OFF**, read back. On the AFG2021, amplitude and offset are checked against its 20 Vpp / ±10 V limits before anything is sent. |
| Multimeter | Keithley DAQ6510 / DMM6500 / DMM7510 / 2000 series, Keysight 344xx, Siglent SDM, Fluke 884x (SCPI) | DC/AC V, DC/AC I, 2W/4W Ω, frequency; range (AUTO or value), NPLC; read once or continuously; mean / std / min / max; trend plot; **Save log** |
| Other | power supplies, SourceMeters, unknown models | listed only (left free for other scripts); double-click to open a SCPI console |

* Every tab also has a SCPI console (Write / Query).
* **To main plot:** DMM readings (V, or A shown in µA) and scope voltage measurements can be added to the main live plot and CSV. They are recorded while the main acquisition is running.
* **Safety:** *All outputs 0 V* also turns the AFG outputs off, and closing the GUI asks whether to do the same. Applying new AFG settings does not change the output on/off state.
* **Connections:** instruments stay connected when the window is closed. *Disconnect all* (or double-clicking a row) releases them for other scripts. Each instrument runs in its own thread.
* **VISA library:** the system VISA (NI-VISA or TekVISA) is used if present; otherwise pyvisa-py (`pip install pyvisa-py pyusb`; USB then also needs libusb). A Keithley meter in the TSP command set is reported; switch it to SCPI first.
* **Commands:** each brand's commands are in `python/instruments/` (one file per brand). The record-length list and the measurement list come from the connected scope's driver.

## Amplifier Bode (adaptive sweep, `bode_gui.py`)

Press **Amplifier Bode…** in the toolbar. It runs an adaptive Bode sweep of an op-amp stage, with the settings editable and the sweep drawn live.

**Before you run:** connect the NI DAQ, and the STM32 if the DAC controller is STM32, in the main window. The Bode window then uses those connections, so nothing is opened twice. It refuses to start if a stimulus block in the main window drives the same NI AO or DAC channels. If the main window is acquiring, it offers to stop that first.

**Settings (left):** all of these are saved with the main window's settings.
* Wiring: NI AO for the sine, NI AI on OUT, optional NI AI on the input, bias DAC and trim DAC (chip, ch), bias voltage, AO amplitude.
* Circuit: R1, R2, Ra, Rb and the datasheet GBW. Below them the window shows the gain, the expected OUT amplitude and f−3dB, and warns if OUT would clip.
* Sweep: passband points, coarse start / stop / points, an optional DC transfer sweep first, and an optional dense reference sweep after.
* Adaptive: the rule and its settings. The rules are:
  * **Two-phase: explore, then −3 dB** (default).
    * Stage 4a, explore: next u = argmax [σn/max σn · (1 + λ·|dμn/du| / max)] over the whole sweep. The GP is refit after every point. Uncertainty gates the score, so each point goes to the most uncertain place left on the axis, and the slope only boosts places where the gain changes. "σ + λ·slope" uses the additive form instead. That sum can pick a spot right next to a measured point when the slope there is high, so its points tend to bunch up.
    * Stage 4b, −3 dB focus: next u = argmax [σn/max σn + γ·exp(−(μn − target)²/2w²)] over the −3 dB bracket, found again from every point so far. The minimum spacing spreads the points on both sides of the crossing.
    * Defaults: 5 + 5 points, λ = 1, γ = 1, w = 1 dB.
  * **One-phase: σ + slope + −3 dB:** all three terms at once, σ + λ·|slope| + γ·near −3 dB.
  * **σ + λ·closeness to −3 dB:** uncertainty plus closeness to the −3 dB gain.
  * **Ax / BoTorch:** Ax minimises (gain − target)² over log f, as in the adaptive AC analysis.

  The other settings are λ, γ, w, the minimum spacing (0.012 decades), and the point counts and range for each rule. Fields the chosen rule doesn't use are greyed out.

The GP fits its noise level from the data (down to about 0.0005 dB). With the old floor of 0.05 dB, σ came out flat along the axis.

**Live view (right):**
* The gain plot shows the measured points by stage (passband grey, coarse blue, explore cyan, focus orange), the GP mean with its 95% interval, the −3 dB target, the current f−3dB estimate with its 95% interval, the single-pole fit, and the next frequency (dotted).
* The phase plot has the fitted ADC delay removed.
* The acquisition panel shows the terms of the current phase (σn, λ·slope and/or γ·near −3 dB), the score, the spots too close to an existing point, and the chosen point.
* **Live estimates** shows G0, f−3dB and its interval, the fit (G, fp), the GBW, the ADC delay, the next frequency and OUT at DC.
* Other tabs: **DC transfer**, **Points** (points flagged in red have a poor sine fit or touch a rail), and **Log**.

**Buttons:**
* **Bias + trim only** runs stage 0.
* **Measure** does bias + trim, then one frequency (shown as a green star).
* **Stop** stops after the current point.

**Results:** at the end of a sweep the window saves a CSV (summary, settings and every point), the report PNG and a PNG of the live view to `results/station_gui/bode/`.

## RC ladder demo (`rc_ladder_live.py`)

This opens the same GUI with the ladder set up: DAC 1_1 → R1 → A → R2 → B → R4 ← DAC 1_3, C_A at A, and C_B ∥ R3 at B. It reads ADS chip 1 CH1 = DAC 1_1, CH2 = A, CH3 = B and CH4 = DAC 1_3. It adds an **RC ladder** tab with:

* the circuit with live node voltages
* **ADC**: OSR and sample rate, with the mean and noise (std over 2 s) of each channel, so you can see what OSR does
* **Components / model**: R1–R4, C_A and C_B, the time constants, and the DC gains. A black dotted model of A and B is drawn over the data and recomputed every second from the recorded DAC edges.
* **Run step sequence**: the 4-step demo, with the hold time worked out from τ. Then **Fit** finds R2, R3, R4, C_A and C_B (R1 fixed) from the data.

Everything stays live. You can drag the V1/V2 sliders, put a DAC on a sine, change OSR or the rate, or type new part values, and the model follows. The wiring and parts are at the top of the file.

## Timing

* The stimulus shapes are **software-timed**. Each update writes one new DC value at the update rate (default 20 Hz). They are meant for slow signals, not as a function generator.
* STM32 path: a DAC write took about 18 ms per call on the bench, and an ADS frame takes about 1–2 ms. All STM32 calls share one USB port and run in one thread.
* NI path: each DAC write is about 240 on-demand DO writes (120 bits, two edges each), so it is much slower. The NI status shows the time per write and warns if the loop falls behind.
* The ADS131A04, the TIA, the STM32 ADC and *Polled* NI AI are read once per update. *Hardware-timed* NI AI runs at its own rate.
* Each value is timestamped at the midpoint of its USB/DAQ call. An NI-path DAC edge is stamped at the end of the call, when CSn rises.

## Files

* `run_station_gui.py`: entry point
* `station_gui.py`: window, stimulus blocks, acquisition / DIO tabs, plot, saving. Pin lists and defaults are at the top of the file.
* `backend.py`: two worker threads (`run_on()` lets other windows run a job in a device thread). `STMWorker` owns the STM32 port (DAC via STM32, ADS131A04, TIA, STM32 ADC and DIO). `NIWorker` owns the USB-6212 (AI, AO, DIO, and DAC via NI).
* `waveforms.py`: DC, Sine, Square, Triangle, Ramp and Steps
* `rc_ladder_live.py`: the RC ladder demo
* `inst_link.py`: connects the External instruments window to the shared `instruments` library in `python/instruments/` (detection and the Scope / FunctionGenerator / Multimeter drivers of each brand). It adds one worker thread per instrument. The same functions can be called from scripts; see `python/instruments/README.md`.
* `instruments_gui.py`: the External instruments window and its tabs
* `bode_engine.py`: the Bode measurement, the GP, the acquisition rules and the report figure. No Tk, so it can also be used from a script.
* `bode_gui.py`: the Amplifier Bode window
* `*_settings.json`: created on close (ports, controller, channels, names, blocks). A restored block starts at DC 0 V until you press Set or Apply.
