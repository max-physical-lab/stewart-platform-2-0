"""Drive frame synchronization, lag clearing and braking for the bench."""
import time

from .lab_settings import WORK_MA
from .servo import Servo


def sync(self, cid: int, s: Servo, ticket=None) -> str | None:
    """Make the motion frame equal to the reading frame here; None, or why not."""
    v, e = s.rpm(), s.err()  # 0x39 alone is small while a speed-limited F5 is still moving: 0x92 is refused then
    if v is None or abs(v) > 2:  # after F7 it reads ±1 for seconds while creeping 0.01°/s of output; 0x92 has the last word
        return f"ID{cid} still moving ({v} RPM): wait, or Stop"
    if e is None or abs(e) > self.SETTLED:
        return f"ID{cid} not settled (0x39 = {e}): press Enable to clear the lag"
    p = s.pos()
    if ticket is not None and ticket.cancelled.is_set():
        return "stopped"
    r = self.lab.dispatch(ticket, lambda: s.send(0x92)) if ticket is not None else s.send(0x92)
    if p is None or not r or r[1] != 1:
        return f"ID{cid} sync failed (0x31 {p}, 0x92 {r and r.hex()})"
    self.off[cid] += p
    self.synced[cid] = True
    return None

def clear_lag(self, cid: int, s: Servo, ticket=None):
    """F3 0 -> 1: the drive's target becomes where it is (it holds here); the frames drift apart, so unsynced."""
    if ticket is not None and self.lab.dispatch(ticket, lambda: (s.send(0xF3, 0), True)[1]) is None:
        return False
    if ticket is None:
        s.send(0xF3, 0)
    time.sleep(0.05)
    if ticket is not None and ticket.cancelled.is_set():
        self.synced[cid] = False
        return False
    if ticket is not None and self.lab.dispatch(ticket, lambda: (s.send(0xF3, 1), True)[1]) is None:
        return False
    if ticket is None:
        s.send(0xF3, 1)
    time.sleep(0.15)
    self.synced[cid] = False
    return True

def brake(self, s: Servo):
    """F7: brakes in ~0.1 s and stays enabled. Sent unpaced (T): this drive never answers it (2026-11-07, G474
    bridge, moving or at rest), and a Q would hold the bus 150 ms for nothing."""
    s.br.send(s.id, s.frame(0xF7), "F7", expect=False)



def settle_current(self, cid: int, s: Servo) -> int | None:
    """The drive's working current in mA, put at WORK_MA. A rebooted drive reads 160 mA for ~2 s before its stored value loads
    (measured 2026-11-24), so a mismatch is read again for 5 s first; a value that stays wrong (an unsaved 0x83 left from a
    session; the flash holds WORK_MA) is written back without saving. A drive that refuses (running) keeps what it reads."""
    def read():
        c = s.cfg(0x83)
        return int.from_bytes(c[-2:], "big") if c else None
    end, ma = time.monotonic() + 5.0, read()
    while ma != WORK_MA and time.monotonic() < end:
        time.sleep(0.5)
        ma = read()
    if ma is not None and ma != WORK_MA:
        try:
            clear_lag(self, cid, s)  # a target the weak current never reached would be chased the moment it rises
            s.set_current(WORK_MA)
            self.say(f"ID{cid} read {ma} mA, set back to {WORK_MA} mA (not saved)")
            return WORK_MA
        except RuntimeError:
            self.say(f"ID{cid} reads {ma} mA and refused {WORK_MA} mA")
    return ma


SPIN_ACC = 240  # F6 ramp: 1/[(256-acc)*50 us] RPM/s = 1250 RPM/s (servo42d-model §2)


def spin(self, cid: int, s: Servo, direction: float | None, ticket) -> str:
    """Constant speed: F6 at spin_rpm (motor shaft, direction > 0 = CW = angle up) for spin_s seconds; the drive times the stop itself."""
    if not direction:
        return "no direction"
    if s.enabled() != 1:
        return f"ID{cid} is released: Enable first"
    rpm = self.spin_rpm if direction > 0 else -self.spin_rpm
    if self.lab.dispatch(ticket, lambda: (s.speed(rpm, SPIN_ACC, run_s=self.spin_s), True)[1]) is None:
        return "stopped"
    self.synced[cid] = False
    return f"ID{cid} spin {rpm} RPM motor ({abs(rpm) / self.ratio:.2f} RPM output) for {self.spin_s:g} s"
