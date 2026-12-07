# Project: Automated Analog and Neuromorphic Integrated Circuits Test Station
# Author: Kaiyuan (Sam) Kang, together with Alson Yau and Simon He
#
# Licensing Terms: This program is licensed under the Creative Commons
# Attribution-NonCommercial 4.0 International License (CC BY-NC 4.0).
# You are free to share and adapt this program for noncommercial purposes,
# provided that appropriate credit is given, a link to the license is provided,
# and any modifications are indicated. Commercial use requires a separate
# license from the copyright holder. See the LICENSE file for the complete
# license terms.
#
# NO WARRANTY: BECAUSE THE PROGRAM IS LICENSED FREE OF CHARGE, THERE IS NO
# WARRANTY FOR THE PROGRAM, TO THE EXTENT PERMITTED BY APPLICABLE LAW.
# EXCEPT WHEN OTHERWISE STATED IN WRITING, THE COPYRIGHT HOLDERS AND/OR
# OTHER PARTIES PROVIDE THE PROGRAM "AS IS" WITHOUT WARRANTY OF ANY KIND,
# EITHER EXPRESSED OR IMPLIED, INCLUDING, BUT NOT LIMITED TO, THE IMPLIED
# WARRANTIES OF MERCHANTABILITY AND FITNESS FOR A PARTICULAR PURPOSE. THE
# ENTIRE RISK AS TO THE QUALITY AND PERFORMANCE OF THE PROGRAM IS WITH YOU.
# SHOULD THE PROGRAM PROVE DEFECTIVE, YOU ASSUME THE COST OF ALL NECESSARY
# SERVICING, REPAIR, OR CORRECTION. IN NO EVENT, UNLESS REQUIRED BY
# APPLICABLE LAW OR AGREED TO IN WRITING, WILL ANY COPYRIGHT HOLDER OR ANY
# OTHER PARTY WHO MAY MODIFY AND/OR REDISTRIBUTE THE PROGRAM BE LIABLE TO
# YOU FOR DAMAGES, INCLUDING ANY GENERAL, SPECIAL, INCIDENTAL, OR
# CONSEQUENTIAL DAMAGES ARISING OUT OF THE USE OR INABILITY TO USE THE
# PROGRAM (INCLUDING, BUT NOT LIMITED TO, LOSS OF DATA, DATA BEING
# RENDERED INACCURATE, LOSSES SUSTAINED BY YOU OR THIRD PARTIES, OR A
# FAILURE OF THE PROGRAM TO OPERATE WITH ANY OTHER PROGRAMS), EVEN IF SUCH
# HOLDER OR OTHER PARTY HAS BEEN ADVISED OF THE POSSIBILITY OF SUCH
# DAMAGES.
#
# ============================================================
# instruments/core.py
# VISA access, auto-detection, the Instrument base class, connect() / initialize()
# ============================================================
"""Core of the external-instrument library.

    detect()       list what is connected (kind, maker, model, serial, VISA address)
    connect(x)     open one instrument by kind ("scope", "afg", "dmm", "psu", "smu"), model or address
    initialize()   open and initialize everything known; returns a Bench (bench.scope, bench.afg, ...)
    close_all()    close everything this library opened

Serial ports (ASRL...) are never probed unless asked, so the STM32 USB-CDC port of the
station is left alone.
"""

import csv
import re
import threading

KIND_NAMES = {"scope": "Oscilloscope", "afg": "Function generator", "dmm": "Multimeter",
              "psu": "Power supply", "smu": "SourceMeter", "other": "Other"}
KINDS = ("scope", "afg", "dmm", "psu", "smu", "other")
ALIASES = {"scope": "scope", "oscilloscope": "scope", "osc": "scope",
           "afg": "afg", "fg": "afg", "awg": "afg", "generator": "afg", "function generator": "afg",
           "dmm": "dmm", "multimeter": "dmm", "meter": "dmm", "daq": "dmm",
           "psu": "psu", "supply": "psu", "power supply": "psu", "power": "psu",
           "smu": "smu", "sourcemeter": "smu", "source meter": "smu"}
VISA_PREFIXES = ("USB", "TCPIP", "GPIB", "ASRL", "VXI", "PXI")
OVERFLOW = 9.0e37                       # most instruments return 9.9E37 for "no value"
VERBOSE = True                          # connect / initialize print what they do


class InstrumentError(RuntimeError):
    """The instrument reported an error, or no matching instrument was found."""


class InstrumentInfo(dict):
    """What *IDN? told us. A dict that also allows attribute access: info.model == info["model"].
    Keys: resource, idn, maker, model, serial, firmware, kind, kind_name, channels, driver."""

    def __getattr__(self, key):
        try:
            return self[key]
        except KeyError:
            raise AttributeError(key) from None

    def __setattr__(self, key, value):
        self[key] = value


_NUM = re.compile(r"[-+]?(?:\d+\.?\d*|\.\d+)(?:[eE][-+]?\d+)?")
_PREFIX = {"G": 1e9, "M": 1e6, "k": 1e3, "K": 1e3, "m": 1e-3, "u": 1e-6, "µ": 1e-6, "n": 1e-9, "p": 1e-12}
_UNITS = ("v", "a", "s", "hz", "sa/s", "ohm", "w", "vpp", "vrms", "pts")


def number(text):
    """The number in the first field of an instrument reply, as float: '+1.5E+03' -> 1500.0,
    '1.0E+03Hz' -> 1000.0, '2.0mV' -> 0.002, '1.00GSa/s' -> 1e9. None for 'no value'
    (9.9E37, '****', nothing numeric)."""
    s = str(text).strip().split(",", 1)[0]
    m = _NUM.search(s)
    if not m:
        return None
    v = float(m.group())
    unit = s[m.end():].strip()
    if len(unit) > 1 and unit[0] in _PREFIX and unit[1:].lower() in _UNITS:
        v *= _PREFIX[unit[0]]
    return None if abs(v) >= OVERFLOW else v


def say(msg):
    if VERBOSE:
        print(msg, flush=True)


# ════════════════════════════════════════════════════════════════
# VISA resource manager and scanning
# ════════════════════════════════════════════════════════════════

_RM = None
_RM_NAME = ""


def open_resource_manager(backend=None):
    """The shared pyvisa ResourceManager: system VISA (NI-VISA / TekVISA / Keysight) if present,
    else pyvisa-py. Returns (rm, backend_name)."""
    global _RM, _RM_NAME
    if _RM is not None and backend is None:
        return _RM, _RM_NAME
    try:
        import pyvisa
    except ImportError:
        raise InstrumentError("pyvisa is not installed: pip install pyvisa, plus NI-VISA "
                              "(or pip install pyvisa-py pyusb)") from None
    if backend:
        _RM, _RM_NAME = pyvisa.ResourceManager(backend), backend
        return _RM, _RM_NAME
    try:
        _RM, _RM_NAME = pyvisa.ResourceManager(), getattr(pyvisa, "BACKEND_NAME", "system VISA")
    except Exception as first:
        try:
            _RM, _RM_NAME = pyvisa.ResourceManager("@py"), "pyvisa-py"
        except Exception:
            raise InstrumentError(f"no VISA library ({first}); install NI-VISA or TekVISA, "
                                  f"or pip install pyvisa-py pyusb") from None
    return _RM, _RM_NAME


def reset_resource_manager():
    """Forget the shared ResourceManager (e.g. to switch VISA backend)."""
    global _RM, _RM_NAME
    _RM, _RM_NAME = None, ""


def list_resources(include_serial=False):
    """VISA addresses the system can see (serial ports left out unless include_serial)."""
    rm, _ = open_resource_manager()
    try:
        names = list(rm.list_resources("?*::INSTR"))
    except Exception:
        names = list(rm.list_resources())
    return [n for n in names if include_serial or not n.upper().startswith("ASRL")]


def _open(rm, name, timeout_ms=2000):
    h = rm.open_resource(name, open_timeout=3000)
    h.timeout = timeout_ms
    h.write_termination = "\n"
    h.read_termination = "\n"
    return h


def parse_idn(idn):
    """'TEKTRONIX,MDO3024,C012345,CF:91.1CT FV:v1.30' -> InstrumentInfo(kind='scope', model='MDO3024', ...).
    The kind and channel count come from the driver that matches the maker and model."""
    parts = [p.strip() for p in idn.split(",")]
    parts += [""] * (4 - len(parts))
    maker, model, serial, firmware = parts[:4]
    maker = re.sub(r"^\*IDN\s+", "", maker, flags=re.I)                  # some Siglents echo a header
    model = re.sub(r"(?i)^model\s*", "", model).replace(" ", "").upper()   # 'TDS 2024B' -> 'TDS2024B'
    info = InstrumentInfo(idn=idn, maker=maker, model=model, serial=serial, firmware=firmware)
    cls = driver_for(info)
    info.update(kind=cls.kind, kind_name=KIND_NAMES[cls.kind], channels=cls.channels_for(model),
                driver=cls.__name__)
    return info


def scan(rm=None, extra=(), skip=(), log=print, include_serial=False, timeout_ms=2000):
    """Open every VISA resource, ask *IDN?, classify. Returns a list of InstrumentInfo; each keeps
    its open pyvisa handle under 'handle' (None if it could not be opened) and any problem under
    'error'. Resources in `skip` are not touched. Low-level: most scripts use detect()."""
    if rm is None:
        rm, _ = open_resource_manager()
    try:
        names = list(rm.list_resources("?*::INSTR"))
    except Exception:
        names = list(rm.list_resources())
    names += [x for x in extra if x and x not in names]
    found = []
    for name in names:
        if name in skip or (name.upper().startswith("ASRL") and not include_serial and name not in extra):
            continue
        entry = InstrumentInfo(resource=name, idn="", kind="other", kind_name=KIND_NAMES["other"], maker="",
                               model="?", serial="", firmware="", channels=1, driver="", handle=None, error=None)
        handle = None
        try:
            handle = _open(rm, name, timeout_ms)
            idn = handle.query("*IDN?").strip()
            entry.update(parse_idn(idn), handle=handle)
            if log:
                log(f"[VISA] {name}: {idn}")
        except Exception as exc:
            entry["error"] = f"{type(exc).__name__}: {exc}"
            if log:
                log(f"[VISA] {name}: not available ({entry['error']})")
            if handle is not None:
                try:
                    handle.close()
                except Exception:
                    pass
        found.append(entry)
    return found


# ════════════════════════════════════════════════════════════════
# Base class
# ════════════════════════════════════════════════════════════════

_OPEN = {}                              # resource -> driver opened by this library
_OPEN_LOCK = threading.Lock()


class Instrument:
    """Any SCPI instrument over VISA. Each kind (Scope, FunctionGenerator, Multimeter, PowerSupply,
    SMU) adds the same functions for every brand; each brand driver fills in its own commands.

        inst.write("CMD")      inst.query("CMD?") -> str     inst.query_float("CMD?") -> float
        inst.idn()   inst.reset()   inst.clear()   inst.wait()   inst.errors() -> [str]
        inst.check("context")  raise InstrumentError if the error queue is not empty
        inst.close()           also works as  with connect("afg") as afg: ...
    """

    kind = "other"
    MAKER = None                        # regex on the *IDN? maker field, for driver_for()
    MODELS = None                       # regex on the model field
    ERROR_QUERY = "SYSTem:ERRor?"

    def __init__(self, handle, info=None):
        self.h = handle
        self.info = InstrumentInfo(info or {})
        self.info.pop("handle", None)
        self.model = self.info.get("model", "?")
        self.channels = self.info.get("channels") or self.channels_for(self.model)
        self.lock = threading.RLock()
        self.h.timeout = 10000
        self.h.write_termination = "\n"
        self.h.read_termination = "\n"

    @classmethod
    def channels_for(cls, model):
        """Number of channels / outputs of a model (drivers override)."""
        return 1

    @property
    def resource(self):
        return self.info.get("resource", "")

    def __repr__(self):
        return f"<{type(self).__name__} {self.info.get('maker', '')} {self.model} at {self.resource}>"

    # ── raw SCPI ────────────────────────────────────────────────
    def write(self, cmd):
        with self.lock:
            self.h.write(cmd)

    def query(self, cmd):
        with self.lock:
            return self.h.query(cmd).strip()

    def query_float(self, cmd):
        v = number(self.query(cmd))
        return float("nan") if v is None else v

    def query_int(self, cmd):
        return int(round(self.query_float(cmd)))

    def write_raw(self, data):
        with self.lock:
            self.h.write_raw(data)

    def read_raw(self):
        with self.lock:
            return self.h.read_raw()

    def query_block(self, cmd, timeout_ms=30000):
        """Send a query that answers with an IEEE 488.2 binary block (#9...), return the bytes."""
        with self.lock:
            old = self.h.timeout
            self.h.timeout = max(old, timeout_ms)
            try:
                return bytes(self.h.query_binary_values(cmd, datatype="B", container=bytearray))
            finally:
                self.h.timeout = old

    # ── IEEE-488.2 basics ───────────────────────────────────────
    def idn(self):
        return self.query("*IDN?")

    def reset(self):
        """*RST (factory default settings), then wait until done."""
        self.write("*RST")
        self.wait()

    def clear(self):
        """*CLS: clear the status registers and error queue."""
        self.write("*CLS")

    def wait(self):
        """*OPC?: block until all pending operations are done."""
        return self.query("*OPC?")

    def errors(self):
        """Read the error queue until it is empty. Returns a list of 'code,"text"' strings."""
        out = []
        for _ in range(32):
            resp = self.query(self.ERROR_QUERY)
            try:
                code = int(float(resp.split(",", 1)[0]))
            except ValueError:
                break
            if code == 0:
                break
            if not (code == -500 and "power on" in resp.lower()):
                out.append(resp)
        return out

    def check(self, context=""):
        """Raise InstrumentError if the instrument reported errors (e.g. a value out of range)."""
        errs = self.errors()
        if errs:
            raise InstrumentError(f"{self.model}{': ' + context if context else ''}: " + "; ".join(errs))

    def initialize(self, reset=False):
        """Put the instrument in a known state for scripting. reset=True also sends *RST."""
        if reset:
            self.reset()
        self.clear()
        return self

    def close(self):
        with _OPEN_LOCK:
            if _OPEN.get(self.resource) is self:
                del _OPEN[self.resource]
        try:
            self.h.close()
        except Exception:
            pass

    def __enter__(self):
        return self

    def __exit__(self, *exc):
        self.close()


class GenericInstrument(Instrument):
    """Detected but no dedicated driver: write / query / errors still work."""


# ════════════════════════════════════════════════════════════════
# Driver registry
# ════════════════════════════════════════════════════════════════

DRIVERS = []                            # filled by @register in the brand files


def register(cls):
    DRIVERS.append(cls)
    return cls


def driver_for(info):
    """The driver class for an *IDN? result (GenericInstrument if none fits). When several match,
    the most specific one (a subclass) wins."""
    hits = [cls for cls in DRIVERS
            if (not cls.MAKER or re.search(cls.MAKER, info.get("maker", ""), re.I))
            and (not cls.MODELS or re.search(cls.MODELS, info.get("model", ""), re.I))]
    return max(hits, key=lambda c: len(c.__mro__)) if hits else GenericInstrument


def make_driver(entry):
    """Wrap an open scan() entry in its driver (does not initialize it)."""
    drv = driver_for(entry)(entry["handle"], entry)
    with _OPEN_LOCK:
        _OPEN[drv.resource] = drv
    return drv


# ════════════════════════════════════════════════════════════════
# detect / connect / initialize
# ════════════════════════════════════════════════════════════════

def detect(include_serial=False, extra=(), show=True):
    """Find every VISA instrument, identify it with *IDN? and say what it is.

        for info in detect():
            print(info.kind, info.model, info.resource)

    Returns a list of InstrumentInfo (kind: scope / afg / dmm / psu / smu / other). Instruments this
    library already has open are listed without being probed again."""
    rm, backend = open_resource_manager()
    with _OPEN_LOCK:
        already = dict(_OPEN)
    found = scan(rm, extra=extra, skip=set(already), log=None, include_serial=include_serial)
    for entry in found:
        h = entry.pop("handle", None)
        if h is not None:
            try:
                h.close()
            except Exception:
                pass
    for res, drv in already.items():
        found.append(InstrumentInfo(drv.info, resource=res, error=None, driver=type(drv).__name__))
    found.sort(key=lambda e: (KINDS.index(e["kind"]), e["resource"]))
    if show:
        print_table(found, backend)
    return found


def print_table(found, backend=""):
    if not found:
        print(f"No VISA instruments found{f' ({backend})' if backend else ''}. Check the USB cable, that the "
              f"instrument is on, and that NI-VISA / TekVISA (or pyvisa-py + pyusb) is installed.")
        return
    print(f"Found {len(found)} VISA instrument(s){f' via {backend}' if backend else ''}:")
    print(f"  {'#':>2}  {'kind':19s} {'maker':22s} {'model':12s} {'driver':18s} address")
    for i, e in enumerate(found):
        if e.get("error"):
            print(f"  {i:>2}  {'(no answer)':19s} {'':22s} {'':12s} {'':18s} {e['resource']}  {e['error']}")
        else:
            print(f"  {i:>2}  {e['kind_name']:19s} {e['maker'].title()[:22]:22s} {e['model'][:12]:12s} "
                  f"{e.get('driver', ''):18s} {e['resource']}")


def _matches(entry, target):
    t = target.strip()
    kind = ALIASES.get(t.lower())
    if kind:
        return entry["kind"] == kind
    if t.upper().startswith(VISA_PREFIXES):
        return entry["resource"].upper() == t.upper()
    return t.upper().replace(" ", "") in entry["model"] or t.upper() in entry.get("serial", "").upper()


def connect(target=None, initialize=True, include_serial=False, **init_kwargs):
    """Open one instrument and return its driver.

        afg   = connect("afg")              first function generator
        scope = connect("MDO3024")          by model (or part of it), or by serial number
        dmm   = connect("USB0::0x05E6::0x6510::04385591::INSTR")    by VISA address
        smu   = connect("smu", reset=True)  extra keywords go to initialize()

    target None takes the first instrument that has a driver. If the instrument is already open
    in this script, the same object is returned."""
    with _OPEN_LOCK:
        for drv in _OPEN.values():
            if target is None or _matches(InstrumentInfo(drv.info), target):
                return drv
    rm, _ = open_resource_manager()
    extra = (target,) if target and target.upper().startswith(VISA_PREFIXES) else ()
    found = scan(rm, extra=extra, log=None, include_serial=include_serial)
    chosen = None
    for e in found:
        ok = e["handle"] is not None and (_matches(e, target) if target else e["kind"] != "other")
        if ok and chosen is None:
            chosen = e
        elif e["handle"] is not None:
            e["handle"].close()
    if chosen is None:
        seen = ", ".join(f"{e['model']} ({e['kind']}) at {e['resource']}" for e in found if not e.get("error"))
        raise InstrumentError(f"no instrument matches {target!r}; found: {seen or 'nothing'}")
    drv = make_driver(chosen)
    say(f"[instruments] {drv.info['kind_name']} {drv.info['maker'].title()} {drv.model} at {drv.resource}"
        f" -> {type(drv).__name__}")
    if initialize:
        drv.initialize(**init_kwargs)
    return drv


class Bench:
    """Everything initialize() opened.

        bench.scope  bench.afg  bench.dmm  bench.psu  bench.smu    first of each kind (None if absent)
        bench.get("scope", 1)                                      second scope
        bench.all()   bench.all("dmm")                             lists
        bench.close()                                              or:  with initialize() as bench: ...
    """

    def __init__(self, drivers, found):
        self.drivers, self.found = list(drivers), list(found)

    def all(self, kind=None):
        kind = ALIASES.get(kind, kind) if kind else None
        return [d for d in self.drivers if kind is None or d.kind == kind]

    def get(self, kind, index=0):
        items = self.all(kind)
        return items[index] if index < len(items) else None

    scope = property(lambda self: self.get("scope"))
    afg = property(lambda self: self.get("afg"))
    dmm = property(lambda self: self.get("dmm"))
    psu = property(lambda self: self.get("psu"))
    smu = property(lambda self: self.get("smu"))

    def close(self):
        for d in self.drivers:
            d.close()

    def __enter__(self):
        return self

    def __exit__(self, *exc):
        self.close()

    def __repr__(self):
        return "<Bench " + ", ".join(f"{d.kind}={d.model}" for d in self.drivers) + ">"


def initialize(kinds=("scope", "afg", "dmm", "psu", "smu"), reset=False, include_serial=False):
    """Detect every instrument, open the ones with a driver, initialize them, return a Bench.

        bench = initialize()
        bench.afg.sine(1e3, vpp=1.0)
        t, v = bench.scope.read_waveform(1)
        bench.close()

    reset=True sends *RST to each one first. Function generators start with their outputs OFF
    and the load set to High Z; power supply outputs are left as they are."""
    found = detect(include_serial=include_serial, show=True)
    kinds = {ALIASES.get(k, k) for k in kinds}
    drivers = []
    with _OPEN_LOCK:
        already = dict(_OPEN)
    rm, _ = open_resource_manager()
    for e in found:
        if e.get("error") or e["kind"] not in kinds:
            continue
        if e["resource"] in already:
            drivers.append(already[e["resource"]])
            continue
        try:
            drv = make_driver(InstrumentInfo(e, handle=_open(rm, e["resource"])))
            drv.initialize(reset=reset)
            drivers.append(drv)
            say(f"[instruments] initialized {e['kind_name']} {e['model']} ({type(drv).__name__})")
        except Exception as exc:
            print(f"[instruments] could not initialize {e['model']} at {e['resource']}: {exc}")
    return Bench(drivers, found)


def close_all():
    """Close every instrument this library opened."""
    with _OPEN_LOCK:
        drivers = list(_OPEN.values())
    for d in drivers:
        d.close()


def save_waveforms(path, waves, header=""):
    """Write a capture dict {channel: (t, v)} to CSV: time column(s) then one column per channel."""
    chans = sorted(waves)
    with open(path, "w", newline="", encoding="utf-8") as f:
        w = csv.writer(f)
        if header:
            w.writerow([f"# {header}"])
        if all(len(waves[c][0]) == len(waves[chans[0]][0]) for c in chans):
            w.writerow(["time_s"] + [f"CH{c}_V" for c in chans])
            t0 = waves[chans[0]][0]
            for i in range(len(t0)):
                w.writerow([f"{t0[i]:.9g}"] + [f"{waves[c][1][i]:.6g}" for c in chans])
        else:
            for c in chans:
                w.writerow([f"CH{c}_time_s", f"CH{c}_V"])
                for t, v in zip(*waves[c]):
                    w.writerow([f"{t:.9g}", f"{v:.6g}"])
    return path
