"""#123: the CI checkout's built products (copied from felix main, never written there) are judged by source.assetsfresh; a stale one
whose rebuild is cheap is rebuilt in this checkout and judged again. Cheap means the two tables source/assetsfresh.py
CHEAP names: the delivery JSON (`host.session.delivery`, ~86 s) and the ball lag JSON (`host.session.balllag`, ~1 min). Every other stale
product (motion space, build, provenance) is expensive and is left stale: the caller fails with the judge's lines, which name the fix.

    uv run python -I tools/ci_products.py     # 0 fresh (after any cheap rebuild) | 1 stale, the reasons on stderr | 2 the judge crashed

Exit 2 is a bug in the judge, not a stale product (source/assetsfresh.py's own convention), so the caller must not read it as a rebuild.
"""

from __future__ import annotations

import re
import subprocess
import sys
from collections.abc import Callable

JUDGE = ["uv", "run", "python", "-m", "source.assetsfresh"]
# (a refusal naming that table only: the provenance report's stale line, or the gate's `stale assets (check: ...`; the module that rebuilds it).
# The delivery first: the lag's fit runs Balance, which reads it.
CHEAP = (
    (re.compile(r"^(delivery\.json\s+stale:|stale assets \(check: delivery,)"), "host.session.delivery"),
    (re.compile(r"^(ball_lag\.json\s+stale:|stale assets \(check: ball lag,)"), "host.session.balllag"),
)

Judge = Callable[[], tuple[int, str]]
Rebuild = Callable[[list[str]], int]


def cheap_only(lines: list[str]) -> bool:
    """True when every refusal line is a cheap table's (and there is at least one)."""
    return bool(lines) and all(any(names.match(ln) for names, _ in CHEAP) for ln in lines)


def _judge_cmd() -> tuple[int, str]:
    p = subprocess.run(JUDGE, capture_output=True, text=True)
    return p.returncode, p.stderr


def _rebuild_cmd(lines: list[str]) -> int:
    for names, module in CHEAP:
        if any(names.match(ln) for ln in lines):
            if rc := subprocess.run(["uv", "run", "python", "-m", module]).returncode:
                return rc
    return 0


def run(judge: Judge = _judge_cmd, rebuild: Rebuild = _rebuild_cmd) -> int:
    rc, err = judge()
    if rc == 0:
        print("ci-products: fresh for this commit")
        return 0
    if rc != 1:
        print(err, file=sys.stderr, end="")
        return 2
    lines = [ln for ln in err.splitlines() if ln.strip()]
    if not cheap_only(lines):
        print(err, file=sys.stderr, end="")
        print(
            "ci-products: stale products whose rebuild is not cheap are left as they are (see the lines above)",
            file=sys.stderr,
        )
        return 1
    print("ci-products: only cheap tables are stale: rebuilding them in this checkout (never felix main's)")
    if rebuild(lines) != 0:
        print("ci-products: the rebuild failed", file=sys.stderr)
        return 1
    rc, err = judge()
    if rc == 0:
        print("ci-products: fresh for this commit after the rebuild")
        return 0
    print(err, file=sys.stderr, end="")
    return 2 if rc == 2 else 1


if __name__ == "__main__":
    sys.exit(run())
