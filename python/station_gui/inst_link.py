# Project: Automated Analog and Neuromorphic Integrated Circuits Test Station
# Author: Kaiyuan (Sam) Kang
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
"""Station GUI glue for the external-instrument library (../instruments).

The drivers and detection live in the shared `instruments` package next to `hardware`, so
scripts and the GUI use the same code. This module only adds what the GUI needs:
one worker thread per instrument, whose results go back to the Tk thread through a queue.
"""

import os
import queue
import sys
import threading
import time

PROJECT_ROOT = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
if PROJECT_ROOT not in sys.path:
    sys.path.insert(0, PROJECT_ROOT)

from instruments.core import KIND_NAMES, OVERFLOW, make_driver, open_resource_manager, scan  # noqa: E402,F401
from instruments.units import fmt_si, parse_si  # noqa: E402,F401
from instruments import FunctionGenerator, Multimeter, PowerSupply, SMU, Scope  # noqa: E402,F401

perf = time.perf_counter


class InstrumentWorker(threading.Thread):
    """Runs every call for one instrument in its own thread. Results are put
    on `events` as ("inst", key, tag, result, error, t_mid) for the GUI."""

    def __init__(self, key, driver, events):
        super().__init__(daemon=True, name=f"visa-{key}")
        self.key, self.drv, self.events = key, driver, events
        self.jobs = queue.Queue()
        self.polls = {}
        self.plock = threading.Lock()
        self._stopping = False

    def submit(self, tag, fn, *args):
        self.jobs.put((tag, fn, args))

    def set_poll(self, tag, period, fn, *args):
        with self.plock:
            self.polls[tag] = [max(period, 0.05), perf(), fn, args]

    def clear_poll(self, tag):
        with self.plock:
            self.polls.pop(tag, None)

    def stop(self, final=None):
        """final: optional callable run on the driver before it is closed."""
        self.jobs.put(("_stop", final, ()))

    def _run(self, tag, fn, args):
        t_a = perf()
        try:
            res, err = fn(*args), None
        except Exception as exc:
            res, err = None, exc
        self.events.put(("inst", self.key, tag, res, err, 0.5 * (t_a + perf())))

    def _setup(self):
        # connecting from the GUI must not change the instrument: no reset, AFG outputs and load left alone
        if isinstance(self.drv, FunctionGenerator):
            return self.drv.initialize(reset=False, outputs_off=False, load=None)
        return self.drv.initialize(reset=False)

    def run(self):
        self._run("setup", self._setup, ())
        while not self._stopping:
            with self.plock:
                due = [(tag, p) for tag, p in self.polls.items() if perf() >= p[1]]
                nxt = min((p[1] for p in self.polls.values()), default=perf() + 0.2)
            for tag, p in due:
                self._run(tag, p[2], p[3])
                p[1] = max(p[1] + p[0], perf())
            try:
                tag, fn, args = self.jobs.get(timeout=max(0.0, min(nxt - perf(), 0.2)))
            except queue.Empty:
                continue
            if tag == "_stop":
                self._stopping = True
                if fn is not None:
                    try:
                        fn()
                    except Exception:
                        pass
                break
            self._run(tag, fn, args)
        self.drv.close()
        self.events.put(("inst", self.key, "closed", None, None, perf()))
