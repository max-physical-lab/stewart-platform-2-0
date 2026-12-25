"""One line for a planted fault: fast and slow hands (tennis, golf and pingpong, sampled), what an honest ball teaches."""
import sys; from loop import *; import carry5x as c5; import io, contextlib
exec(open(__file__.replace("handfew", "carry10")).read().split("for late in")[0]); exec(open(__file__.replace("handfew", "honest")).read().split("for deg in")[0])
B = [f"tennis{i}" for i in range(8)] * 3 + ["golf", "pingpong"] * 6 + [f"rand{i}" for i in range(24)]
f = [c5.go(b, 1000 + i, 80, "stops", False) for i, b in enumerate(B)]; s = [go(b, 2000 + i, True) for i, b in enumerate(B)]
d = np.array([x for i in range(16) if (x := out(f"tennis{i % 8}", i)) is not None]); p = np.array([placed(f"tennis{i % 8}", i, 2.1) for i in range(16)], float)
print(f"fast: rail {sum(x[0] for x in f)}/60 out max {max(x[1] for x in f):.0f} | slow: rail {sum(x[0] for x in s)}/60 past max {max(x[1] for x in s):.0f} | rolls out: drag off {np.median(d[:, 1] - d[:, 0]):+.0f} worst {np.abs(d[:, 1] - d[:, 0]).max():.0f} | placed on 2.1 deg: level off at 4 s {np.median(p[:, 5]):.0f}, ends {p[:, 2].max():.0f}")
