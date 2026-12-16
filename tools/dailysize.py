"""Number 5 of the daily report (tools/dailyreport.py): the program size per zone and what is left of its budget (tools/complexity_gate.py)."""

from __future__ import annotations

from datetime import datetime, timedelta
from typing import Any

from tools import complexity_gate as cg
from tools import debtreport as dr


def size(now: datetime) -> dict[str, Any] | None:
    """5: lines per zone at origin/main, the budget left (host/ in lines, tests/ in statements), how much of tests/'s allowance the window used and the
    net lines of the last 24 h per zone (the top four)."""
    base = cg.window_base(now)
    if base is None:
        return None
    ref = "origin/main"
    sizes, old = cg.zone_sizes_at(ref), cg.zone_sizes_at(base[0])
    allowance = cg.tests_allowance(sizes, old)
    grew = sizes["tests"].stmts - old["tests"].stmts
    net = {z: a - d for z, (a, d) in dr.net_lines(ref, now - timedelta(hours=24)).items()}
    return {
        "lines": {z: v.lines for z, v in sizes.items()},
        "stmts": sizes["tests"].stmts,
        "left": cg.budget_left(sizes, old),
        "tests_used": round(
            grew / allowance, 3
        ),  # of the window's allowance (re-measure the floor from this: >1 means the gate rejects)
        "net": dict(sorted(net.items(), key=lambda kv: -abs(kv[1]))[:4]),
    }
