"""The G474's `LOG!` over the link (no host session open): the last boot's note, the CPU load while ON, and the console's last lines
(S = bus state with TEC/REC per bus, A/X/E = bus-off, requests given up on, protocol errors).

    PYTHONPATH=. uv run python -m bench.fwlog [--port P] [--wait 2.5]
"""
from __future__ import annotations

import argparse
import time

from host import owner
from host.linkio import open_serial

from .recover import default_port


def read_log(port: str, wait: float = 2.5, word: bytes = b"LOG!\n") -> str:
    owner.refuse_if_owned("bench.fwlog", "use host.client fw log (the hub reads it for you)")  # (host/owner.py)
    with open_serial(port, 115200, timeout=0.2) as s:
        s.reset_input_buffer()
        s.write(word)
        end, buf = time.time() + wait, b""
        while time.time() < end:
            buf += s.read(4096)
    return buf.decode("ascii", "replace")


if __name__ == "__main__":
    ap = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    ap.add_argument("--port", default=None)
    ap.add_argument("--wait", type=float, default=2.5)
    ap.add_argument("--word", default="LOG!", help="the console word: LOG! (default), or TRC! to dump the trace ring (env drg_st10_trace*)")
    a = ap.parse_args()
    print(read_log(a.port or default_port(), a.wait, a.word.encode() + b"\n"))
