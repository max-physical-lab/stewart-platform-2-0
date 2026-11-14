"""Connection, reconnect and idle feedback for the bench device."""
import glob
import time

from .bridge import Bridge
from .offline import OfflineBridge


def poll(self):
    while True:
        if self.osc.active:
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

