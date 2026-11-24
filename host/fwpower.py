"""The G474's power states (docs/hardware/controller-g474.md §6): the
commands of the host's Power card and what the firmware does when a drive
fails. A mixin of host/firmware.py G474 (its frames, reads and fields).

States (`state`):
  booting   power-up: configure, find each origin, then off
  off       drives disabled, the platform where it fell (reads go on)
  enabling  F3 1 per drive, then (once all are enabled) 0x92 → F5 here, per drive; on
  on        the host's crank angles go out as F5 on the 800 Hz timer
            (silent past USB_FAULT: fault, the last targets held)
  stopped   F7: every drive braked to rest and holding; the host ignored
  fault     something failed: the running drives hold where they were
            (the heartbeat; after an E-stop no F5 at all: the F7 stands),
            the host ignored
  clearing  0x3D sent to the tripped drives; stopped once they re-enable
            and are resynced (0x92 there), else fault again
Commands (`power`; others: ValueError):
  enable   off or stopped, the platform at rest (its zero is where the
           last read put it; a stop must have braked), no leg tripped, and
           from stopped every drive enabled
  release  on or stopped at rest, or fault (the way out of any fault): F5
           where each drive stands, F3 0 RELEASE_AFTER later, off; Enable
           then re-zeros every drive where it rests. A machine whose boot
           failed has no origins: power-cycle it (reset)
  stop     on, enabling, fault, clearing: F7 to the running drives (in fault
           and clearing the hold heartbeat ends: they brake and hold)
  clear    a fault of stall trips only (0x9D on some legs), or tripped legs
           while off (released from a fault: back to off, F3 0): 0x3D, no reads
           of those legs through the deaf window (§6: 300 ms), CLEAR_WAIT,
           then 0x92 and F5 0 there (stopped; off if the other drives were
           not running: F3 0, checked); a leg that did not re-enable, or a
           new failure meanwhile, ends in fault
"""

from __future__ import annotations

import numpy as np

from .fwbase import FwBase

RELEASE_AFTER = 0.01  # s from the F5 here to the F3 0 (the reference there, the lag gone)
RECHECK = 0.01  # s: a check whose 0x3A is not in yet looks again (a read slot later)
ENABLE_TRIES = 2  # a drive that did not take F3 1 gets it again this many times before the Enable faults (firmware/g474/core/fw_cfg.h)
CHECK_FOR = 0.5  # s a clear's check waits for its 0x3A at most (past MISSES × NO_REPLY: a silent leg's)
CLEAR_QUIET = 0.32  # s after 0x3D before the leg is read again (§6: no requests within 300 ms; DEAF ends 0.315)


class Power(FwBase):
    def _fail(self, why: str, trip: bool = False, hold_target: bool = False) -> None:
        """Into fault (`trip`: a stall trip, which clear can undo); during a
        fault or clearing the cause is added (clearing then ends in fault)."""
        if self.state in ("fault", "clearing"):
            self._say(why)
            self.trip_only &= trip
            self.relapse = True
            return
        braked = self.state == "stopped" and self.braked  # an E-stop stands: no hold heartbeat over the F7
        self.state, self.fault, self.trip_only, self.braked = "fault", why, trip, braked
        if not hold_target:  # the others hold where they are; a silent host: the last targets (§5)
            self.target = self.N * (self.q - self.c)
        if not braked:  # braking (F7): let it finish, an F5 here would end the deceleration
            self._f5_all()
        self._rewake()  # the hold heartbeat (lumped) from now

    def _say(self, why: str) -> None:
        """Add a cause to the fault (a clear from off has none yet); once each
        (a dead drive's misses refire)."""
        if not self.fault:
            self.fault = why
        elif why not in self.fault:
            self.fault = f"{self.fault}; {why}"

    def _at_rest(self, action: str) -> None:
        if np.abs(self.qd).max() > self.REST:
            raise ValueError(f"{action}: the platform is moving (stop, let it come to rest)")

    def power(self, action: str) -> None:
        self._power(action)
        self._rewake()  # its frames, timed steps and new state: the firmware's next step is due sooner

    def _power(self, action: str) -> None:
        s, t, drives, n = self.state, self.p.t, self.p.drives, self.p.n
        tripped = [i for i, d in enumerate(self.drives) if d == "tripped"]
        if action == "enable" and s in ("off", "stopped"):
            self._at_rest(action)
            if tripped:
                raise ValueError(f"enable: legs {tripped} are tripped (0x3E): Clear first")
            if s == "off":
                for i, dv in enumerate(drives):  # F3 1 first: it clears the lag a disabled drive gathered and shifts its coordinates by it (servo42d-model §5); the zero follows in _enabled
                    self._tx(i, 3, lambda ta, dv=dv: dv.f3(ta, True))
                    self.drives[i] = "on"
                self._expect(range(n))
                self.en_tries = 0
                self.state = "enabling"
                self._at(t + self.SETTLE, self._enabled)
            elif not self.enabled.all():  # stopped after a clear that never ran the others
                legs = np.flatnonzero(~self.enabled).tolist()
                raise ValueError(f"enable: legs {legs} are disabled: Release, then Enable")
            else:
                self.target = self.N * (self.q - self.c)  # resume where it stands
                self.state, self.fault, self.usb_t, self.braked = "on", None, t, False
                self._f5_all()
        elif action == "release" and s in ("on", "stopped", "fault"):
            if s != "fault":
                self._at_rest(action)
            elif len(self.booted) < n:
                raise ValueError("release: the boot failed, there are no origins: power-cycle the machine")
            self.target = self.N * (self.q - self.c)  # F5 where each stands: no lag for F3 0 to refuse (§4)
            self._f5_all()
            self.state, self.fault, self.braked = "off", None, False
            self._at(t + RELEASE_AFTER, self._release)
        elif action == "stop" and s in ("on", "enabling", "fault", "clearing"):
            for i, dv in enumerate(drives):
                if self.drives[i] == "on":
                    self._tx(i, 2, dv.f7)
            if s in ("on", "enabling"):
                self.state = "stopped"
            self.braked = True
        elif action == "clear" and tripped and s in ("fault", "off"):
            if s == "fault" and not self.trip_only:
                raise ValueError(f"clear: not only stall trips ({self.fault}): Release, then Enable")
            running = all(d == "on" for d in self.drives if d != "tripped")
            self.clear_to = "stopped" if s == "fault" and running else "off"
            self.trip_only = True  # from off: only these trips are left
            for i in tripped:
                self._tx(i, 2, drives[i].clear)
                self.drives[i] = "clearing"
                self.epoch[i] += 1  # a read asked before the 0x3D still says tripped
                self.quiet[i] = t + CLEAR_QUIET
            self.state, self.relapse = "clearing", False
            self._at(t + self.CLEAR_WAIT, lambda: self._expect(tripped))  # past every re-enable (1.28–1.38 s): asked now
            self._at(t + self.CLEAR_WAIT, lambda: self._cleared(tripped))
        elif action == "clear" and s in ("fault", "off"):
            raise ValueError("clear: no drive is tripped: Release, then Enable")
        else:
            raise ValueError(f"{action}: not while {s}" if action in ("enable", "release", "stop", "clear")
                             else f"power {action!r}: enable, release, stop or clear")

    def _enabled(self) -> None:
        if self.state not in ("enabling", "stopped"):  # released or failed meanwhile
            return
        if not self._fresh(range(self.p.n)):
            self._at(self.p.t + RECHECK, self._enabled)
        elif not self.enabled.all():
            miss = np.flatnonzero(~self.enabled).tolist()
            if self.state == "enabling" and self.en_tries < ENABLE_TRIES:  # asked again: a lost frame is not a fault yet
                self.en_tries += 1
                for i in miss:
                    self._tx(i, 3, lambda ta, dv=self.p.drives[i]: dv.f3(ta, True))
                self._expect(miss)
                self._at(self.p.t + self.SETTLE, self._enabled)
                return
            self._fail(f"enable: legs {miss} did not take F3 1")
        elif self.state == "enabling":
            for i in range(self.p.n):
                self._zero_here(i)  # where it stands now, lag cleared: 0x92 (0x39 ~ 0), then the F5 that holds there
                self._f5(i, 0.0)
            self.state, self.usb_t = "on", self.p.t

    def _release(self) -> None:
        if self.state != "off":
            return
        for i, dv in enumerate(self.p.drives):
            self._tx(i, 3, lambda ta, dv=dv: dv.f3(ta, False))
            if self.drives[i] != "tripped":  # Enable waits for a clear of those
                self.drives[i] = "off"
        self._expect(range(self.p.n))
        self._at(self.p.t + self.SETTLE, self._released)

    def _released(self) -> None:
        if self.state == "off" and not self._fresh(range(self.p.n)):
            self._at(self.p.t + RECHECK, self._released)
            return
        held = np.flatnonzero(self.enabled).tolist()
        if held and self.state == "off":
            for i in held:
                self.drives[i] = "on"
            self.target = self.N * (self.q - self.c)
            self._fail(f"release: legs {held} refused F3 0 (still running)")

    def _cleared(self, which: list, until: float | None = None) -> None:
        if self.state != "clearing":
            return
        until = self.p.t + CHECK_FOR if until is None else until
        if not self._fresh(which) and self.p.t < until:
            self._at(self.p.t + RECHECK, lambda: self._cleared(which, until))
            return
        unknown = [i for i in which if self.k_en[i] <= self.since[i]]  # silent since: not judged on an old read
        bad = [i for i in which if not self.enabled[i] and i not in unknown]
        for i in which:
            if i in unknown:
                self.drives[i] = "off"  # not driven (no 0x92 on an old read); re-enabled, it holds where it is
            elif i in bad:
                self.drives[i] = "tripped" if self.tripped[i] else "off"
            elif self.clear_to == "off":  # re-enabled by the 0x3D: disabled again, at rest in place
                self._tx(i, 3, lambda ta, dv=self.p.drives[i]: dv.f3(ta, False))
                self._expect([i])
                self.drives[i] = "off"
            else:
                self._zero_here(i)  # resync: Δ shifted by the lag it dropped (servo42d-model §5)
                self._f5(i, 0.0)
                self.drives[i] = "on"
        if bad or unknown or self.relapse:
            if bad:
                self._say(f"legs {bad}: did not re-enable after 0x3D")
            if unknown:
                self._say(f"legs {unknown}: no 0x3A after 0x3D")
            self.trip_only &= not (bad or unknown)
            self.state = "fault"  # a Stop meanwhile (braked) stands
            return
        self.state, self.fault = self.clear_to, None
        if self.clear_to == "off":  # every drive left running disabled too, the F3 0s checked like a release's
            self.braked = False  # disabled: no F7 stands any more
            for i, d in enumerate(self.drives):
                if d == "on":
                    self._tx(i, 3, lambda ta, dv=self.p.drives[i]: dv.f3(ta, False))
                    self._expect([i])
                    self.drives[i] = "off"
            self._at(self.p.t + self.SETTLE, self._released)
