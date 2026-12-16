"""The command line's argument types: what a verb row's `type` strings (host/contract/verbs.py Arg) parse to, and the bounds checked at the prompt."""

from __future__ import annotations

import argparse
import base64
import json
import math
import re
from typing import Any

from host.contract import verbs


def finite(text: str) -> float:
    """A number the wire can carry: `nan`, `inf` and 1e999 are not JSON (the hub refuses the whole line, which the client cannot tie to its command)."""
    v = float(text)
    if not math.isfinite(v):
        raise argparse.ArgumentTypeError(f"{text!r}: want a finite number")
    return v


finite.__name__ = "number"  # (argparse names a type by it: "invalid number value")


def _list(text: str, conv, counts: tuple[int, ...] | None, what: str) -> list:
    """The one comma-separated-numbers parser: `text` split and converted by `conv`, its length one of `counts` (None: any), else `what` is the message."""
    v = [conv(x) for x in text.split(",")]
    if counts is not None and len(v) not in counts:
        raise argparse.ArgumentTypeError(f"{text!r}: {what}")
    return v


def floats(n: int | None):
    return lambda text: _list(text, finite, None if n is None else (n,), f"{n} comma-separated numbers")


def legs_arg(text: str):
    return "all" if text == "all" else [int(x) for x in text.split(",")]


def ma6(text: str) -> list:
    v = _list(text, int, (1, 6), "6 comma-separated integers, or one (every leg's)")
    return v * 6 if len(v) == 1 else v  # one value: the six legs' (a type rule, not a CLI special case)


def rig_target(text: str) -> float | list[float] | str:
    """A rig-typed target ("pose|deg6|num"): one number (the theta of every leg in --legs), or six comma-separated numbers (a pose on the
    platform, six thetas on the crank-level rig: the rig says which), or `home` (the hub's own home pose, which the client fills in)."""
    if text == "home":
        return text
    v = _list(text, finite, (1, 6), "one number, or six comma-separated numbers")
    return v[0] if len(v) == 1 else v


TYPES: dict[str, Any] = {
    "num": finite,
    "int": int,
    "leg": int,
    "str": str,
    "slug": str,
    "pose": floats(6),
    "deg6": floats(6),
    "ma6": ma6,
    "xy": floats(2),
    "legs": legs_arg,
    "pose|deg6|num": rig_target,
}


def _value(v: str) -> float | bool | str | list[float]:
    """A pair's value: true/false, a number, x,y,… (a list of numbers), else the text."""
    if v in ("true", "false"):
        return v == "true"
    try:
        return [finite(x) for x in v.split(",")] if "," in v else finite(v)
    except (
        ValueError,
        argparse.ArgumentTypeError,
    ):  # (not a number, or one the wire cannot carry: the text, which the host's own type check names)
        return v


def params(pairs: list[str]) -> dict:
    """k=v … -> {k: num|bool|list|str} (_value); a pair without `=` is a usage error."""
    out = {}
    for p in pairs:
        k, eq, v = p.partition("=")
        if not eq or not k:
            raise argparse.ArgumentTypeError(f"{p!r}: key=value")
        out[k] = _value(v)
    return out


_PAIR = re.compile(r"^[A-Za-z_]\w*=")  # (a k=v pair: a JSON text starts with a bracket, a parameter's name never does)


def json_or_pairs(tokens: list[str]):
    """What `--<name>` of a JSON argument takes: one JSON text or FILE, or k=v pairs (the flat parameters; a table's rows need JSON)."""
    if all(_PAIR.match(t) for t in tokens):
        return params(tokens)
    if len(tokens) == 1:
        return json_arg(tokens[0])
    raise argparse.ArgumentTypeError(
        f"{' '.join(tokens)!r}: one JSON text or FILE, or k=v pairs (positional arguments go before the option)"
    )


class JsonOrPairs(argparse.Action):
    """The argparse action of a JSON argument (`json_or_pairs`); what it cannot read is a usage error, as any argument's is."""

    def __call__(self, parser, namespace, values, option_string=None):
        try:
            setattr(namespace, self.dest, json_or_pairs(list(values or [])))
        except argparse.ArgumentTypeError as e:
            parser.error(f"argument {option_string}: {e}")


def json_file(path: str):
    """A JSON value from a file; a file that is not there, or not JSON, is a usage error with its path (not a traceback)."""
    try:
        with open(path) as f:
            return json.load(f)
    except (OSError, ValueError) as e:
        raise argparse.ArgumentTypeError(f"{path}: {e}") from e


def json_arg(text: str):
    """A JSON value given in place (it starts with { or [) or read from a file (`--params '{"amp": 5}'`, `--params '{}'`, or a path)."""
    if text.lstrip()[:1] in ("{", "["):
        try:
            return json.loads(text)
        except ValueError as e:
            raise argparse.ArgumentTypeError(f"{text[:60]!r}: not JSON ({e})") from e
    return json_file(text)


def blob_file(path: str) -> str:
    try:
        with open(path, "rb") as f:
            return base64.b64encode(f.read()).decode()
    except OSError as e:
        raise argparse.ArgumentTypeError(f"{path}: {e}") from e


def bounded(conv, a: verbs.Arg):
    """The converter of a bounded argument: the host's bounds (verbs.Arg lo, hi) checked at the command line, a list (six values) too."""
    if a.lo is None:
        return conv

    def checked(x: str):
        v = conv(x)
        for y in v if isinstance(v, list) else [v]:
            if not a.lo <= y <= a.hi:
                raise argparse.ArgumentTypeError(f"{a.name} {a.lo:g}..{a.hi:g}, not {y:g}")
        return v

    return checked
