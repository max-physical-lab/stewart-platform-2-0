"""How long one run of each row takes, and its slowest moments."""
import collections, time
from tests import stopbench as sb, test_stop_rule as t
_send = sb.Bench.send
T = collections.defaultdict(list)
def send(self, msg, stop_at=None, how="stop"):
    a = time.perf_counter(); c = time.thread_time(); _send(self, msg, stop_at, how); T[how if stop_at else "alone"].append((time.perf_counter() - a, time.thread_time() - c, self.whole, str(msg)[:50], stop_at and stop_at[:3]))
sb.Bench.send = send
from tests.test_stop_rule import *  # noqa
def test_zz_print():
    for how, v in T.items():
        print(how, len(v), "wall", round(sum(x[0] for x in v), 2), "cpu", round(sum(x[1] for x in v), 2), "whole", sum(x[2] for x in v), "wall of whole", round(sum(x[0] for x in v if x[2]), 2))
        for x in sorted(v, key=lambda x: -x[0])[:8]: print("    ", round(x[0], 3), round(x[1], 3), x[2:])
