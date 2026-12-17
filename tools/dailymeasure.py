"""The measurement primitives of the daily report (#1028): a number that cannot be read says why ("not measured: <why>"), never 0, and a
source that another number already read is not read twice. Shared by tools/dailyreport.py and its metric modules; a value is measured when it
is not a "not measured" string."""

from __future__ import annotations

import subprocess
from collections.abc import Callable
from typing import Any

NM = "not measured"

MEASURE_ERRORS = (
    OSError,
    ValueError,
    KeyError,
    TypeError,
    IndexError,
    AttributeError,
    ArithmeticError,
    subprocess.SubprocessError,
    SystemExit,
)


def nm(why: str) -> str:
    """The value of a number that cannot be read: its reason, never a 0."""
    return f"{NM}: {why}"


def unmeasured(v: Any) -> bool:
    """True for a metric's "not measured: <why>" value. Other strings (a mode, a label) are values, not reasons."""
    return isinstance(v, str) and v.startswith(NM)


def measure(why: str, fn: Callable[[], Any]) -> Any:
    """One number's value, or `not measured: <why>`. A source that raised (the error is named; SystemExit too: debtreport and the jobdesk
    helpers exit the process when their tool fails) or that gave None is not a 0 and not a missing line."""
    try:
        v = fn()
    except MEASURE_ERRORS as e:
        return nm(f"{why} ({type(e).__name__}: {str(e).strip()[-200:] or 'no message'})")
    return nm(why) if v is None else v


def part(d: dict[str, Any], key: str) -> dict[str, Any]:
    """The previous day's block of one number; a number that was not measured that day compares with nothing."""
    v = d.get(key)
    return v if isinstance(v, dict) else {}


def delta(now: float | None, before: float | None, fmt: str = "{:+.1f}") -> str:
    return "" if now is None or before is None else f" ({fmt.format(now - before)})"


def measured_from(source: Any, why: str, fn: Callable[[], Any]) -> Any:
    """A number read from a source another number already read: that source's reason when it could not be read."""
    return source if unmeasured(source) else measure(why, fn)
