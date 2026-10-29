"""tests/fake_g474.py in a process of its own (python -m tests.fake_g474_proc [hz]): a G474 that does not share the host's GIL, as the real one
does not. Prints its pty device, then serves until it is terminated."""

import sys
import time

from tests.fake_g474 import FakeG474

if __name__ == "__main__":
    g = FakeG474(hz=float(sys.argv[1]) if len(sys.argv) > 1 else 800.0)
    print(g.device, flush=True)
    try:
        while True:
            time.sleep(1.0)
    except KeyboardInterrupt:
        pass
    g.close()
