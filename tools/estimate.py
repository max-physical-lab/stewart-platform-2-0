"""The estimate CLI over the library in estimates/estimate.py (which the host's client also uses):

  estimate.py line [--machine M] -- CMD…   the line for CMD
  estimate.py show                         each signature: machine, runs, median, p90
  estimate.py backtest                     measured accuracy: each run predicted from the runs before it
  estimate.py backfill | pull              history from existing stage records / from the other Mac
  estimate.py deploy --svc S [--assets]    deploy time from ~/sp2-state/deploy.log (+ the assets build)

The library's names are re-exported here for the script-mode readers beside this file (tools/stages.py imports this
module as `estimate`).
"""

from __future__ import annotations

import argparse
import shlex
import sys

try:  # run as a script (tools/ is sys.path[0]): the repo root carries estimates/
    from estimates import estimate_history as hist
    from estimates.estimate import (
        Est,
        backtest_report,
        deploy_lines,
        estimate,
        fmt,
        line,
        p90,
        pipeline_line,
        progress,
        pytest_finished,
        pytest_header,
        show_table,
        timed,
    )
except ImportError:  # imported as tools.estimate from a process without the repo root on sys.path: add it, then retry
    from pathlib import Path

    sys.path.insert(0, str(Path(__file__).resolve().parent.parent))
    from estimates import estimate_history as hist
    from estimates.estimate import (
        Est,
        backtest_report,
        deploy_lines,
        estimate,
        fmt,
        line,
        p90,
        pipeline_line,
        progress,
        pytest_finished,
        pytest_header,
        show_table,
        timed,
    )

__all__ = [
    "Est",
    "backtest_report",
    "deploy_lines",
    "estimate",
    "fmt",
    "hist",
    "line",
    "p90",
    "pipeline_line",
    "progress",
    "pytest_finished",
    "pytest_header",
    "show_table",
    "timed",
]


def main(argv: list[str] | None = None) -> int:
    argv = list(sys.argv[1:] if argv is None else argv)
    cmd: list[str] = []
    if "--" in argv:
        i = argv.index("--")
        argv, cmd = argv[:i], argv[i + 1 :]
    ap = argparse.ArgumentParser(prog="estimate.py", description="time estimates from the run history")
    ap.add_argument("verb", choices=("line", "show", "backtest", "backfill", "pull", "deploy"))
    ap.add_argument("--machine")
    ap.add_argument("--svc", default="sim")
    ap.add_argument("--assets", action="store_true", help="deploy: the build runs first too")
    a = ap.parse_args(argv)
    if a.verb == "line":
        print(line(shlex.join(cmd), a.machine))
    elif a.verb == "show":
        print(show_table())
    elif a.verb == "backtest":
        print(backtest_report())
    elif a.verb == "backfill":
        print(f"backfill: {hist.backfill()} new records")
    elif a.verb == "pull":
        print(hist.pull())
    else:
        print("\n".join(deploy_lines(a.svc, a.assets)))
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
