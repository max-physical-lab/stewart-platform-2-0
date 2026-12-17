"""The one test gate for every coding agent (CLAUDE.md rule 3; #1275).

pytest refuses to start unless it runs inside a jobdesk task (`JOBDESK_TASK` is set by jobdesk for every task it runs). The refusal
names the command to use instead. A run that must happen outside the queue states why:

    SP2_NO_JOBDESK='<why>' uv run pytest ...

and the reason is written to ~/.local/state/sp2/no-jobdesk.log with the time, the user, the directory and the command line.
Continuous integration sets SP2_NO_JOBDESK in its workflows (a GitHub runner is not a jobdesk task).

This file sits at the repository root, so it loads for every `pytest` run from the checkout, whichever tests it names.
"""

from __future__ import annotations

import datetime
import getpass
import os
import sys
from pathlib import Path

import pytest

ESCAPE = "SP2_NO_JOBDESK"
LOG = Path.home() / ".local" / "state" / "sp2" / "no-jobdesk.log"


def escape_reason(env: dict[str, str]) -> str:
    """The written reason from the escape hatch, empty when it is not set."""
    return env.get(ESCAPE, "").strip()


def refusal(args: list[str]) -> str:
    """The message a refused run prints: the queue form of the same command."""
    files = " ".join(args) if args else "tests/<file>.py"
    return (
        "pytest refused: not inside a jobdesk task (JOBDESK_TASK is unset; CLAUDE.md rule 3).\n"
        f"  run it through the queue:  jobdesk test {files}\n"
        f"  or, with a reason that is written to a log:  {ESCAPE}='<why>' uv run pytest ..."
    )


def record_escape(reason: str, args: list[str]) -> None:
    """Append who ran unqueued pytest, where, and why, to the log (never fails the run)."""
    line = "\t".join(
        [
            datetime.datetime.now(datetime.timezone.utc).strftime("%Y-%m-%dT%H:%M:%SZ"),
            getpass.getuser(),
            os.getcwd(),
            " ".join(sys.argv),
            " ".join(args),
            reason,
        ]
    )
    try:
        LOG.parent.mkdir(parents=True, exist_ok=True)
        with LOG.open("a", encoding="utf-8") as f:
            f.write(line + "\n")
    except OSError as err:  # the log is a record, not a gate: say so and go on
        sys.stderr.write(f"pytest: could not write {LOG}: {err}\n")


def pytest_configure(config: pytest.Config) -> None:
    if os.environ.get("JOBDESK_TASK"):
        return
    args = [str(a) for a in config.args]
    reason = escape_reason(dict(os.environ))
    if reason:
        record_escape(reason, args)
        return
    raise pytest.UsageError(refusal(args))
