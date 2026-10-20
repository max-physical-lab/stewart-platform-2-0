import multiprocessing as mp
from concurrent.futures import ProcessPoolExecutor
from tests.test_ident_servo import CASES, one

if __name__ == "__main__":
    with ProcessPoolExecutor(7, mp_context=mp.get_context("spawn")) as ex:
        for name, (j0, td, p, kp, kv) in zip(CASES, ex.map(one, CASES)):
            m = CASES[name]
            tk, tv = p["kp"] * m.get("kp", 1.0), p["kv"] * m.get("kv", 1.0)
            print("%-8s J0 %.3f/%.2f  td %+.3f ms  kp %+.1f%%  kv %+.1f%%  kp*kv %+.1f%%" % (name, j0, m.get("j0", 1.0), (td - p["td"] - m.get("td", 0)) * 1e3, (kp / tk - 1) * 100, (kv / tv - 1) * 100, (kp * kv / tk / tv - 1) * 100), flush=True)
