import math, time
def work():
    t = time.perf_counter(); d = {}; s = 0.0
    for i in range(4_000_000):
        s += math.sin(i & 1023) * 0.5
        d[i & 255] = s
    return time.perf_counter() - t
print(f"loop {min(work() for _ in range(3)):.3f} s")
