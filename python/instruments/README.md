# instruments — external bench instruments

Python library for the bench instruments around the test station: oscilloscopes, function
generators, multimeters, power supplies and SourceMeters connected over VISA (USB, LAN or GPIB).

Each kind of instrument has one set of functions. The brand files fill in each company's
commands, so the same script runs on a Tektronix, Keysight, Rigol or Siglent instrument.
`detect()` reads `*IDN?` and picks the right driver.

```
python/
├── hardware/          the station itself: NI DAQ, STM32, DAC80508, ADS131A04, TIA
├── instruments/       external instruments over VISA (this folder)
│   ├── core.py        detect / connect / initialize, Instrument base class
│   ├── scope.py       Scope              what every oscilloscope can do
│   ├── afg.py         FunctionGenerator  what every function generator can do
│   ├── dmm.py         Multimeter         common SCPI meters (one driver for most brands)
│   ├── psu.py         PowerSupply        common SCPI supplies
│   ├── smu.py         SMU                SourceMeters
│   ├── tektronix.py   Tektronix scopes, AFGs, PWS supplies
│   ├── keysight.py    Keysight / Agilent scopes, generators, supplies
│   ├── rigol.py       Rigol scopes, generators, supplies
│   ├── siglent.py     Siglent scopes, generators, supplies
│   ├── keithley.py    Keithley DMM6500 / DAQ6510, 2450 / 2400 SMUs, 2230 supplies
│   └── examples/      01 ... 06
└── station_gui/       the control GUI; its External instruments window uses this library
```

## Setup

* `pip install pyvisa numpy`
* A VISA library: NI-VISA, Keysight IO Libraries or TekVISA. Without one: `pip install pyvisa-py pyusb`.
* Keithley DAQ6510 / DMM6500 / DMM7510 / 2450 must be in the SCPI command set (the default).
  If one was switched to TSP: Menu > System > Settings > Command Set, then power-cycle.

To see what is connected and which driver each instrument gets:

```
python -m instruments
```

Serial ports (ASRL...) are never probed unless asked, so the STM32 port of the station is left alone.

## Quick start

```python
import instruments as inst

inst.detect()                         # kind, maker, model, driver, VISA address

bench = inst.initialize()             # open + initialize everything that has a driver
afg, scope = bench.afg, bench.scope   # None if not connected

afg.sine(1e3, vpp=1.0)                # 1 kHz, 1 Vpp, output on
scope.autoset()
t, v = scope.read_waveform(1)         # numpy arrays: seconds, volts
print(scope.measure("freq", 1))       # Hz

bench.close()
```

Opening one instrument (it is initialized unless `initialize=False`):

```python
afg   = inst.connect("afg")                     # by kind: scope, afg, dmm, psu, smu
scope = inst.connect("MDO3024")                 # by model (or serial number)
dmm   = inst.connect("USB0::0x05E6::0x6510::04385591::INSTR")   # by VISA address

with inst.connect("dmm") as dmm:                # closed at the end of the block
    print(dmm.measure_vdc())
```

## Functions

**Oscilloscope** (`Scope`)

```python
scope.run()  scope.stop()  scope.single()  scope.autoset()  scope.force_trigger()
scope.channel(1, scale=0.5, offset=0, coupling="DC", probe=10, bandwidth="20M", on=True)
scope.timebase(scale=200e-6, position=50, record_length=10_000)
scope.trigger(source=1, level=0.0, slope="rise", mode="auto")
scope.trigger_level_50()
scope.acquisition("average", averages=16)          # "sample", "average", "hires", "peak"
scope.measure("freq", 1)          scope.measure("phase", 1, 2)          scope.measure_all(1)
t, v = scope.read_waveform(1)     waves = scope.capture([1, 2], single=True)
scope.save_capture("data.csv", waves)              scope.screenshot("screen.png")
scope.state()
```

Measurements: freq, period, pk2pk (vpp), amplitude, mean, rms, crms, max, min, high, low,
rise, fall, pduty (duty), nduty, pwidth (width), nwidth, povershoot, novershoot, phase, delay.
`measure()` returns None when the scope has no value (e.g. no full cycle on screen).

**Function generator** (`FunctionGenerator`)

```python
afg.sine(1e3, vpp=1.0, offset=0, phase=0, channel=1)
afg.square(1e3, 2.0, duty=50)    afg.ramp(500, 1.0, symmetry=20)    afg.triangle(500, 1.0)
afg.pulse(1e3, 3.3, offset=1.65, width=50e-6)      afg.noise(0.5)      afg.dc(1.5)
afg.arbitrary(samples, frequency=100, vpp=2.0)     # one period of your own waveform
afg.sine(1e3, 1.0, cycles=5)                       # one burst of 5 cycles
afg.sine(1e3, 1.0, cycles=5, interval=0.01)        # 5 cycles every 10 ms
afg.sine(1e3, 1.0, duration=2.0)                   # on for 2 s, then off
afg.sweep(100, 10e3, time=1.0, spacing="log")      afg.sweep_off()
afg.set_frequency(f)  afg.set_amplitude(vpp)  afg.set_offset(v)  afg.set_phase(deg)
afg.set_load("highz")  afg.set_load(50)            afg.output(True)  afg.output(False)  afg.all_off()
afg.state(1)
```

Amplitudes are Vpp into the load you set; `initialize()` sets High Z and turns the outputs off.

**Multimeter** (`Multimeter`)

```python
dmm.measure_vdc()  dmm.measure_vdc(range=10, nplc=10)  dmm.measure_vac()  dmm.measure_idc()
dmm.measure_resistance(four_wire=True)  dmm.measure_frequency()
dmm.configure("vdc", range="AUTO", nplc=1)   dmm.read()   dmm.read_many(100)   dmm.average(50)
```

**Power supply** (`PowerSupply`)

```python
psu.set(5.0, current=0.1, channel=1, on=True)      psu.set_voltage(3.3, 2)   psu.set_current(0.05, 2)
psu.output(True, 1)   psu.all_off()
psu.measure_voltage(1)   psu.measure_current(1)   psu.measure_power(1)   psu.state(1)
```

**SourceMeter** (`SMU`)

```python
smu.source_voltage(1.0, current_limit=1e-3)   smu.read()   smu.set_level(2.0)
smu.source_current(1e-6, voltage_limit=5)     v, i = smu.iv_sweep(np.linspace(0, 1, 21))
smu.output(False)
```

Every instrument also has `write()`, `query()`, `idn()`, `reset()`, `errors()`, `check()` and
`close()` for anything the library does not cover.

## Supported instruments

| | Oscilloscope | Function generator | Multimeter | Power supply | SourceMeter |
|---|---|---|---|---|---|
| Tektronix | MDO3000/4000, MSO/DPO2000-4000, 3 Series MDO, TBS1000C/2000; 2 Series and 4/5/6 Series MSO; TDS1000/2000/3000, TBS1000(B) | AFG1000/2000/3000/31000 | DMM4040/4050 | PWS2000/4000 | |
| Keysight / Agilent | InfiniiVision X-Series (EDUX1052, DSOX1000-4000) | 33500B, 33600A, EDU33210, 33210A/33220A/33250A | 34401A, 3441x, 3446x, 3447x, EDU34450A | E36300, EDU36311A, E3631A, E364x | |
| Rigol | DS1000Z, DS2000, MSO5000, DS/MSO7000, MSO8000, DHO800-4000 | DG800-DG5000 | | DP700, DP800, DP900 | |
| Siglent | SDS800X HD, SDS1000X HD, SDS2000X Plus/HD, SDS3000X HD, SDS5000X, SDS6000; SDS1000X-E, SDS1000X, SDS2000X-E | SDG800 ... SDG6000X | SDM3045X/3055/3065X | SPD3303X, SPD1000X | |
| Keithley | | | DMM6500, DAQ6510, DMM7510, 2000, 2001, 2010, 2100, 2110 | 2220, 2230, 2231A | 2450, 2460, 2461, 2470, 2400 series |
| Fluke | | | 8845A, 8846A | | |

The Tektronix MDO3024 / AFG2021 drivers are used on the bench, and the Keithley DAQ6510 / 2450
drivers use the commands of the station's working scripts. The other drivers were written from
the programmer manuals and have not been run on the real instruments yet. If one misbehaves,
`inst.connect(...).errors()` and the manual's command list are the first things to check. Instruments of other brands are listed as "Other" and still
work with `write()` / `query()`.

## Adding a model or brand

Subclass the kind's class, say which `*IDN?` it matches, and fill in the commands:

```python
from instruments.core import register
from instruments.psu import PowerSupply

@register
class MyPSU(PowerSupply):
    MAKER = r"ACME"                   # regex on the maker field of *IDN?
    MODELS = r"^PS30"                 # regex on the model field
    CHANNEL_RULES = ((r"^PS303", 3),)

    def output(self, on=True, channel=1):
        self.write(f"OUTP{channel} {'ON' if on else 'OFF'}")
        return on
```

Put it in a brand file and import that file in `__init__.py`; `detect()` then uses it.
