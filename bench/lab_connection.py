"""Connection, reconnect and idle feedback for the bench device."""
import glob
import time

from .bridge import Bridge
from .offline import OfflineBridge


def poll(self):
    last_bus = 0.0
    while True:
        if self.osc.active or self.group.active:
            if self.br.error:
                self.lab.offline(self.br.error)
            time.sleep(0.05)
            continue
        if getattr(self.br, "tainted", False):
            time.sleep(0.1)
            continue
        try:
            with self.lock:
                if self.br.error:
                    raise ConnectionError(self.br.error)
                if time.monotonic() - last_bus > 2.0:
                    last_bus = time.monotonic()
                    self.buses = self.br.bus_states(0.2)
                for cid, s in list(self.servos.items()):
                    p, en = s.pos(), s.enabled()
                    st = self.state[cid]
                    st["axis"] = p
                    st["deg"] = None if p is None else self.deg(p + self.off[cid])
                    st["enabled"] = en
                    st["synced"] = self.synced[cid]
                    st["ok"] = p is not None
                    if p is not None:
                        st["seen"] = time.monotonic()
        except (OSError, ConnectionError) as exc:
            self.lab.offline(f"device disconnected: {exc}")
            for st in self.state.values():
                st["ok"] = False
            self.fan_pct = None  # a replugged bridge restarts with the fan off; never show the old duty
            if glob.glob("/dev/cu.usbmodem*"):  # the board is back: reopen it without a click, after the port settles
                time.sleep(1.0)
                self.reconnect()
        time.sleep(0.1)

def reconnect(self):
    ticket = self.lab.begin("reconnect")
    if ticket is None:
        return "device busy: stop or wait before reconnecting"
    error = ""
    try:
        ports = sorted(glob.glob("/dev/cu.usbmodem*"))
        port = self.port if self.port in ports else ports[0] if len(ports) == 1 else ""
        with self.lock:
            self.br.close()
            self.br = OfflineBridge("not connected")
            self.servos.clear()
            self.state.clear()
            self.off.clear()
            self.zero_source.clear()
            self.synced.clear()
            self.fan_pct = None
            if not port:
                raise ConnectionError(f"no unique USB serial device: {ports}")
            self.br = Bridge(port)
            self.port = port
        result = self._scan(ticket)
        return f"reconnected: {result}; page zero reset"
    except (OSError, ConnectionError) as exc:
        error = f"reconnect failed: {exc}"
        with self.lock:
            self.br = OfflineBridge(error)
        return error
    finally:
        self.lab.finish(ticket, error, offline=bool(error))

