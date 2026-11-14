"""Drive frame synchronization, lag clearing and braking for the bench."""
import time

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

