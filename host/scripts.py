"""Scripted runs for the host (control page Script mode), in Python. name -> Script(label, trajectory(t) -> offset [mm, deg] added to
where the host's move home ends (ScriptRun; host/live.py plans it to
motion_space.json's home, Plant.home), duration s, push (wrench, t0, t1) or
None: a wrench on the platform
(N, N·m about its center, world frame: it does not turn with the plate)
from t0 to t1 s into the script). The host streams the trajectory as it is
(no shaping, no gate: the scripts are written inside the drives' limits
and the motion space: the same numbers the retired JS twin used (removed in f116335d), which
tests/test_space.py pins them to (frozen: tests/fixtures/js/scenarios.json); tests/test_space_assets.py walks them);
a push is the simulated world's (balance/plant.py `wrench`), not the host's.
push*: hold home and take a hand-sized push (10 N sideways / 0.5 N·m tilt)
for 0.5 s, then let go.

host/scriptrun.py ScriptRun is the host mode that runs one: a planned move home first, so the
script starts from home whatever the setpoint was.
"""

from __future__ import annotations

import functools
from dataclasses import dataclass, field
from typing import Callable

import numpy as np

from host.rigdata import EASE


def smoothstep(u: float) -> float:
    return 0.0 if u <= 0 else 1.0 if u >= 1 else u * u * (3 - 2 * u)


def _move(to, T: float):
    return lambda t: np.asarray(to, float) * smoothstep(t / T)


def _sine(amp, f: float):  # faded in over its first period (no velocity step at t = 0)
    return lambda t: np.asarray(amp, float) * smoothstep(t * f) * np.sin(2 * np.pi * f * t)


AT_ZERO = lambda t: np.zeros(6)  # the offset 0 at every t: stand at home (not ident.calibrate.HOME, the home pose)


@dataclass(frozen=True)
class Script:
    label: str
    trajectory: Callable[[float], np.ndarray]
    duration: float
    push: tuple[tuple, float, float] | None = None


_FIXED = {
    "hold": Script("stand still at home", AT_ZERO, 0.3),
    "heave": Script("rise 20 mm in 0.5 s", _move([0, 0, 20, 0, 0, 0], 0.5), 0.8),
    "tilt": Script("roll 12°, pitch −8° in 0.5 s", _move([0, 0, 0, 12, -8, 0], 0.5), 0.8),
    "sway": Script("1 Hz sine: x 15, z 8 mm, pitch 6°, yaw 10°", _sine([15, 0, 8, 0, 6, 10], 1), 3),
    "fast": Script("3 Hz sine: z 15 mm, roll 8° (at the drive limit)", _sine([0, 0, 15, 8, 0, 0], 3), 2),
    "push": Script("10 N sideways push for 0.5 s", AT_ZERO, 1, ((10, 0, 0, 0, 0, 0), 0.1, 0.6)),
    "pushTilt": Script("0.5 N·m tilting push for 0.5 s", AT_ZERO, 1, ((0, 0, 0, 0.5, 0, 0), 0.1, 0.6)),
}


class Progress:
    """The one script clock (P1.14b2): the progress along a script (s, 0..duration), advanced by the tick's time at a rate that eases toward 1
    while it runs and toward 0 while it is paused (`ease` s each way: the command is never a step). Every script's run uses it, on both rigs
    and in the sim: a pause or a resume is `want = False` / `True`."""

    def __init__(self, duration: float, ease: float = EASE):
        self.duration, self.ease = duration, ease
        self.prog, self.rate, self.want, self.last = 0.0, 1.0, True, None

    def advance(self, now: float) -> float:
        dt = 0.0 if self.last is None else max(0.0, now - self.last)
        self.last = now
        goal = 1.0 if self.want else 0.0
        self.rate += max(-dt / self.ease, min(dt / self.ease, goal - self.rate))
        self.prog = min(self.duration, self.prog + self.rate * dt)
        return self.prog


# ---- the one registry (P1.14b2 verb series step 3): every script by name, with the kinds it runs on and the numbers it takes. The sim's
# fixed scripts above are the sim's; excite (the real machine's, the multisine about home) is built from its numbers, certified by the real
# path (host/realscripts.py). SCRIPTS is the sim's view of the table (the parameterless ones); REGISTRY is the table.
SIM, REAL = frozenset({"sim"}), frozenset({"real"})
EXCITE_DEFAULTS = {"scale": 0.25, "secs": 6.0, "taper": 1.0}  # the real machine's excite, when a command leaves a number out
MIN_TAPER = 0.2  # s: a script ends in a fade to home (a cut at full amplitude is a step the drives would take as one)


def excite(scale: float, secs: float, taper: float) -> Script:
    """ident/servo.py's excite about home, `scale` of it, `secs` long, faded out over the last `taper` s (ValueError: out of range)."""
    from ident import servo  # noqa: PLC0415 (lazy: the sim's table loads no ident)
    from ident.calibrate import HOME  # noqa: PLC0415

    if not 0 < scale <= 1:
        raise ValueError(f"excite scale {scale!r}: want 0 < scale ≤ 1")
    if not 0 < secs <= servo.T_END:
        raise ValueError(f"excite secs {secs!r}: want 0 < secs ≤ {servo.T_END:g} (the stream's length)")
    if not MIN_TAPER <= taper <= secs:
        raise ValueError(f"excite taper {taper!r}: want {MIN_TAPER:g} ≤ taper ≤ secs (it ends faded out, at home)")

    def trajectory(t: float) -> np.ndarray:
        return (1.0 - smoothstep((t - (secs - taper)) / taper)) * (servo.excite(t, scale) - HOME)
    return Script(f"Excite ×{scale:g}, {secs:g} s, taper {taper:g} s", trajectory, secs)


def _fixed(s: Script) -> Script:
    """A parameterless script's builder: the script itself."""
    return s


@dataclass(frozen=True)
class Entry:
    """One script of the registry: the kinds it runs on, its numbers (defaults), and what it builds from them."""
    name: str
    kinds: frozenset
    build: Callable[..., Script]
    defaults: dict = field(default_factory=dict)

    def make(self, **params) -> Script:
        return self.build(**{**self.defaults, **params})


def _gen(kind: str) -> Callable[..., Script]:
    """A host/scriptgen.py builder, imported at use (it imports this module)."""
    def build(**p) -> Script:
        from . import scriptgen  # noqa: PLC0415
        return getattr(scriptgen, kind)(**p)
    return build


VMAX = 250.0  # deg/s of crank: a generated script's default speed cap (user 2026-11-29); excite's is the host's ceiling (vmax 0)
GEN_DEFAULTS = {
    "wave": {"amp": 5.0, "hz": 0.3, "secs": 20.0, "mix": 3, "seed": 0, "ramp": 2.0},
    "brown": {"amp": 5.0, "fc": 0.5, "secs": 30.0, "seed": 0, "ramp": 2.0},
    "chirp": {"amp": 5.0, "f0": 0.1, "f1": 2.0, "secs": 30.0, "ramp": 2.0},
}
REGISTRY: dict[str, Entry] = {**{n: Entry(n, SIM, functools.partial(_fixed, s)) for n, s in _FIXED.items()},
                              "excite": Entry("excite", REAL, excite, EXCITE_DEFAULTS),
                              **{n: Entry(n, REAL, _gen(n), d) for n, d in GEN_DEFAULTS.items()}}
SCRIPTS: dict[str, Script] = {n: e.make() for n, e in REGISTRY.items() if SIM <= e.kinds and not e.defaults}  # the sim's view
