"""The real machine's stream budget as a table (P1.14 criterion 1): host/streambudget.py's StreamBudget at a pose grid over the
certified extents (web/assets/motion_space.json), saved with provenance (source/provenance.py) and read back as a Budget (host/streamparts.py)
with no simulator: the real path imports this module, never the dynamics.

Cells: the grid's boxes. A cell's room is the least corner room (each leg) less ERR_ROOM, the worst shortfall of that least against the exact
room at VALID random poses in the cell (build measures it per cell and reports the largest). A cell with a corner or a validation pose off
reach or gravity-limited is refused (None, or GravityLimit, as StreamBudget gives them). Off the grid is None (edge of reach).
At a pose the answer's J, A, V, y, VA are the nearest corner's (their measured error is reported, not subtracted: room is the bound that gates).

Built by `uv run python -m host.budgettable` (web/assets/budget_table.npz; an assets stage, stamp day). The loader refuses a table whose inputs
or terms moved (provenance.check).
"""

from __future__ import annotations

import itertools
import json
import math
from dataclasses import asdict, dataclass
from pathlib import Path

import numpy as np

from .rate import RATE
from .streamparts import GravityLimit, Local

ASSETS = Path(__file__).resolve().parent.parent / "web" / "assets"
NAME = "budget_table.npz"
AXIS_NODES = 3  # grid nodes per pose axis: 3⁶ = 729 nodes, 2⁶ = 64 cells
VALID = 8  # validation poses per cell (seeded: the same table from the same inputs)
SEED = 0
TABLE_VERSION = 1  # bump with any change to what the table holds
INPUTS = (ASSETS / "rig.json", ASSETS / "stewart.xml", ASSETS / "servo.json", ASSETS / "delivery.json", ASSETS / "motion_space.json")


@dataclass(frozen=True)
class Report:
    cells: int
    cells_valid: int
    room_err: float  # rad/s²: the largest per-cell shortfall (the bound the room is lowered by)
    room_err_rel: float  # the same, over the largest room in the table
    J_rel: float  # largest relative error of the nearest corner's J at a validation pose
    A_rel: float
    y_abs: float  # largest absolute error of the nearest corner's catch-up y


def _terms(rate: float, n: int) -> dict:
    return {"version": TABLE_VERSION, "rate": rate, "axis_nodes": n, "valid": VALID, "seed": SEED}


def _grid(lo, hi, n: int):
    axes = [np.linspace(lo[k], hi[k], n) for k in range(6)]
    nodes = np.array(list(itertools.product(*axes)))  # C order: node index = ravel over (n,)*6
    return nodes


def _local_at(budget, pose):
    """The budget's answer at pose, or None (off reach) or GravityLimit's own; both are refusals at a node or validation pose."""
    try:
        return budget.at(pose)
    except GravityLimit:
        return None


def build(budget, lo, hi, rate: float = RATE, n: int = AXIS_NODES) -> tuple[dict, Report]:
    """The table's arrays (and the measured report) of `budget` (any Budget: StreamBudget on the platform) over the box [lo, hi]."""
    lo, hi = np.asarray(lo, float), np.asarray(hi, float)
    nodes = _grid(lo, hi, n)
    N = len(nodes)
    locs = [_local_at(budget, p) for p in nodes]
    ok = np.array([L is not None for L in locs])
    J = np.zeros((N, 6, 6)); A = np.zeros((N, 6, 6)); V = np.zeros((N, 6, 6)); VA = np.zeros((N, 6, 6)); room = np.zeros((N, 6))
    S = max((L.y.shape[0] for L in locs if L is not None), default=0)
    y = np.zeros((N, S, 6))
    for k, L in enumerate(locs):
        if L is not None:
            J[k], A[k], V[k], VA[k], room[k], y[k] = L.J, L.A, L.V, L.VA, L.room, L.y
    h = (hi - lo) / (n - 1)
    m = n - 1
    cells = m ** 6
    cell_room = np.zeros((cells, 6)); cell_ok = np.zeros(cells, bool)
    rng = np.random.default_rng(SEED)
    err_room = np.zeros(cells); J_rel = A_rel = y_abs = 0.0
    for c, idx in enumerate(itertools.product(range(m), repeat=6)):
        base = np.array(idx)
        corners = [int(np.ravel_multi_index(base + np.array(o), (n,) * 6)) for o in itertools.product((0, 1), repeat=6)]
        if not ok[corners].all():
            continue
        least = room[corners].min(axis=0)
        worst = 0.0
        good = True
        for _ in range(VALID):
            p = lo + (base + rng.random(6)) * h
            L = _local_at(budget, p)
            if L is None:
                good = False
                break
            worst = max(worst, float((least - L.room).max()))
            near = int(np.ravel_multi_index(np.rint((p - lo) / h).astype(int).clip(0, n - 1), (n,) * 6))
            J_rel = max(J_rel, float(np.abs(J[near] - L.J).max() / max(np.abs(L.J).max(), 1e-12)))
            A_rel = max(A_rel, float(np.abs(A[near] - L.A).max() / max(np.abs(L.A).max(), 1e-12)))
            y_abs = max(y_abs, float(np.abs(y[near][:L.y.shape[0]] - L.y).max()))
        if not good:
            continue
        cell_ok[c] = True
        err_room[c] = max(worst, 0.0)
        cell_room[c] = least - max(worst, 0.0)
    valid_rooms = cell_room[cell_ok]
    peak = float(valid_rooms.max()) if valid_rooms.size else 0.0
    eps = float(err_room[cell_ok].max()) if cell_ok.any() else 0.0
    rep = Report(cells, int(cell_ok.sum()), eps, eps / peak if peak else math.inf, J_rel, A_rel, y_abs)
    arrays = {"J": J, "A": A, "V": V, "VA": VA, "node_ok": ok, "y": y, "cell_room": cell_room, "cell_ok": cell_ok,
              "lo": lo, "hi": hi, "n": np.array(n)}
    return arrays, rep


def write(path: Path, arrays: dict, rep: Report, W: float, C: float, rate: float, n: int, inputs=INPUTS, prov_path: Path | None = None) -> None:
    from source import provenance  # noqa: PLC0415 — the builder only (the loader checks it too)

    np.savez(path, **arrays, W=np.array(W), C=np.array(C), report=np.array(json.dumps(asdict(rep))))
    provenance.record(NAME, "host.budgettable", "uv run python -m host.budgettable", ["host/budgettable.py"], list(inputs),
                      _terms(rate, n), path=prov_path)


class TableBudget:
    """The stream filter's Budget (host/streamparts.py) from a table: W, C; at(pose) the cell's room and the nearest corner's answer."""

    def __init__(self, z, rep: dict):
        self.W, self.C = float(z["W"]), float(z["C"])
        self.lo, self.hi = z["lo"], z["hi"]
        self.n = int(z["n"])
        self.h = (self.hi - self.lo) / (self.n - 1)
        self.z = {k: z[k] for k in ("J", "A", "V", "VA", "node_ok", "y", "cell_room", "cell_ok")}
        self.report = rep

    def at(self, pose) -> Local | None:
        p = np.asarray(pose, float)
        if not (np.all(p >= self.lo) and np.all(p <= self.hi)):
            return None
        f = (p - self.lo) / self.h
        base = np.minimum(np.floor(f).astype(int), self.n - 2)
        cell = int(np.ravel_multi_index(base, (self.n - 1,) * 6))
        if not self.z["cell_ok"][cell]:
            return None
        node = int(np.ravel_multi_index(np.rint(f).astype(int).clip(0, self.n - 1), (self.n,) * 6))
        room = self.z["cell_room"][cell]
        if (room <= 0).any():
            raise GravityLimit(p, np.flatnonzero(room <= 0))
        z = self.z
        return Local(J=z["J"][node], A=z["A"][node], V=z["V"][node], y=z["y"][node], VA=z["VA"][node], room=room)

    def holds(self, pose, dyn=None) -> bool:
        """Room at pose (StreamBudget.holds' test): True off the grid's edge of reach, as there."""
        try:
            return self.at(pose) is not None
        except GravityLimit:
            return False


def load(path: Path = ASSETS / NAME, rate: float = RATE, n: int = AXIS_NODES, inputs=INPUTS, prov_path: Path | None = None) -> TableBudget:
    """The table at `path`, refused (RuntimeError, what changed) when its inputs or terms moved since it was made."""
    from source import provenance  # noqa: PLC0415

    if not Path(path).exists():
        raise RuntimeError(f"no {Path(path).name}: run `uv run python -m host.budgettable`")
    provenance.check(NAME, inputs=list(inputs), terms=_terms(rate, n), path=prov_path)
    z = np.load(path, allow_pickle=False)
    return TableBudget(z, json.loads(str(z["report"])))


def main() -> None:
    from host.dynamics import Dynamics  # noqa: PLC0415 — the builder: the platform's dynamics
    from host.streambudget import StreamBudget  # noqa: PLC0415

    rig = json.loads((ASSETS / "rig.json").read_text())
    B = StreamBudget(Dynamics(rig), RATE)
    ms = json.loads((ASSETS / "motion_space.json").read_text())
    lo = [e["min"] for e in ms["extents"]]
    hi = [e["max"] for e in ms["extents"]]
    arrays, rep = build(B, lo, hi)
    write(ASSETS / NAME, arrays, rep, B.W, B.C, RATE, AXIS_NODES)
    print(json.dumps(asdict(rep), indent=1))


if __name__ == "__main__":
    main()
