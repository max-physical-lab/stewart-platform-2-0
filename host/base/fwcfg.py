"""The C firmware's numbers and names, read from the one place they are written (firmware/g474/core/fw_cfg.h for the drive, bus and delivery; firmware/g474/machines/stewart/machine.h for this machine's facts; the wire's enums: `enum`), never copied: the host's link and
modes (the G474's tick, its rest speed, how long a cleared drive waits …), host/link/reads.py's read thresholds.

`const("TICK")` is `#define FW_TICK <value>`'s number. The value may be a constant arithmetic expression as C reads it: numbers
(an `f` suffix refused: the header's floats are doubles; an int stays an int, so 1/2 is 0 as in C), + − * /, parentheses, and other
FW_ names (`(FW_REENABLE + 0.08)`). Anything
else (a cast, a function-like macro, a name that is not FW_) is refused with KeyError, naming the line: a number the host would
misread is a build that stops, not a silent copy (the SIM once failed to start on FW_FOLLOW_SPAN written as an expression)."""

from __future__ import annotations

import ast
import functools
import operator
import re
from pathlib import Path
from typing import NamedTuple

CORE = Path(__file__).resolve().parents[2] / "firmware" / "g474" / "core"
CFG = CORE / "fw_cfg.h"
MACHINE = (
    CORE.parent / "machines" / "stewart" / "machine.h"
)  # what `const` reads with no path: the Stewart's; another machine's facts come from `machine`
OPS = {ast.Add: operator.add, ast.Sub: operator.sub, ast.Mult: operator.mul}


@functools.cache
def _defines(path: Path) -> dict[str, str]:
    """FW_<name> -> its value's text (comments and the line's end stripped), each object-like #define of the header."""
    text = re.sub(r"/\*.*?\*/", " ", path.read_text(), flags=re.S)
    return {
        m.group(1): m.group(2).split("//")[0].strip()
        for m in re.finditer(r"^#define\s+FW_(\w+)[ \t]+(.+)$", text, re.M)
    }


@functools.cache
def _merged() -> dict[str, str]:
    """The machine header's and fw_cfg.h's defines merged (each name lives in one of them; KeyError: one in both)."""
    machine, cfg = _defines(MACHINE), _defines(CFG)
    if both := machine.keys() & cfg.keys():
        raise KeyError(f"defined in both {MACHINE.name} and {CFG.name}: {sorted(both)}")
    return {**machine, **cfg}


def const(name: str, path: Path | None = None) -> float:
    """`FW_<name>`'s value (in machine.h or fw_cfg.h), evaluated (KeyError: not defined, or not a constant arithmetic expression)."""
    return float(_eval(name, _defines(path) if path is not None else _merged(), ()))


class MachineDef(NamedTuple):
    """What a machine's machine.h says that the host's motor layer is shaped by: its wire frames and their bounds."""

    name: str
    n: int  # drives
    per_bus: int
    buses: int
    ratio: tuple[float, ...]  # motor turns per output turn, by drive
    max_turns: int  # |whole turns| a CONFIG, ORIGIN or q_ref may name
    fan: bool  # its HEALTH carries the fan's tail
    esp: bool  # its HEALTH carries the ESP link's tail


def _ratio(path: Path, i: int) -> float:
    """`FW_RATIO_OF(i)`: a constant's name, or `((i) ? a : b)`."""
    text = re.sub(r"/\*.*?\*/", " ", path.read_text(), flags=re.S)
    found = re.search(r"^#define\s+FW_RATIO_OF\(i\)\s+(.+?)\s*$", text, re.M)
    body = found.group(1) if found else ""
    if by_drive := re.fullmatch(r"\(\(i\) \? ([\d.]+) : ([\d.]+)\)", body):
        return float(by_drive.group(1 if i else 2))
    if re.fullmatch(r"FW_\w+", body):
        return const(body.removeprefix("FW_"), path)
    raise KeyError(f"{path}: FW_RATIO_OF(i) is {body!r}, neither a constant nor ((i) ? a : b)")


@functools.cache
def machine(name: str = "stewart") -> MachineDef:
    """The machine of firmware/g474/machines/`name`."""
    path = CORE.parent / "machines" / name / "machine.h"
    n, per_bus, buses, turns, fan, esp = (
        int(const(k, path)) for k in ("N", "PER_BUS", "NB", "MAX_TURNS", "FAN", "ESP")
    )
    return MachineDef(name, n, per_bus, buses, tuple(_ratio(path, i) for i in range(n)), turns, bool(fan), bool(esp))


@functools.cache
def enum(header: str, first: str, prefix: str) -> tuple[tuple[str, int], ...]:
    """The C enum of `header` (in firmware/g474/core) whose first member is `first`: (each name without `prefix`, lowercased; its value),
    in order, each value as C gives it (written, or the last one plus one). KeyError: no such enum."""
    text = re.sub(r"/\*.*?\*/", " ", (CORE / header).read_text(), flags=re.S)
    for body in re.findall(r"\benum\s*\{([^}]*)\}", text):
        items = [x.strip() for x in body.split(",") if x.strip()]
        if items and items[0].partition("=")[0].strip() == first:
            out, v = [], -1
            for x in items:
                name, _, val = (s.strip() for s in x.partition("="))
                v = int(val, 0) if val else v + 1
                out.append((name.removeprefix(prefix).lower(), v))
            return tuple(out)
    raise KeyError(f"no enum starting {first} in {header}")


def _eval(name: str, defs: dict[str, str], seen: tuple[str, ...]) -> int | float:
    if name in seen:
        raise KeyError(f"FW_{name} is defined through itself in {CFG.name}")
    if name not in defs:
        raise KeyError(f"FW_{name} is not defined in {CFG.name}")
    src = defs[name]
    py = re.sub(r"\bFW_(\w+)\b", r"\1", src)  # (the names as Python names)
    if re.search(r"\d[fFlLuU]\b", src):
        raise KeyError(f"FW_{name} = {src}: a suffixed literal (the host reads the header's doubles)")
    try:
        tree = ast.parse(py, mode="eval").body
    except SyntaxError:
        raise KeyError(f"FW_{name} = {src}: not a constant arithmetic expression") from None

    def ev(n) -> int | float:
        if isinstance(n, ast.Constant) and isinstance(n.value, int | float) and not isinstance(n.value, bool):
            return n.value
        if isinstance(n, ast.BinOp) and isinstance(n.op, ast.Div):
            a, b = ev(n.left), ev(n.right)
            return (
                int(a / b) if isinstance(a, int) and isinstance(b, int) else a / b
            )  # (C: an int quotient truncates toward 0)
        if isinstance(n, ast.BinOp) and type(n.op) in OPS:
            return OPS[type(n.op)](ev(n.left), ev(n.right))
        if isinstance(n, ast.UnaryOp) and isinstance(n.op, ast.USub | ast.UAdd):
            return -ev(n.operand) if isinstance(n.op, ast.USub) else ev(n.operand)
        if isinstance(n, ast.Name) and re.search(rf"\bFW_{n.id}\b", src):
            return _eval(n.id, defs, (*seen, name))
        raise KeyError(f"FW_{name} = {src}: not a constant arithmetic expression")

    return ev(tree)


STEWART = machine()
QOK_ALL = (1 << int(const("N"))) - 1  # STATUS.qok when every leg's q is valid (fw_config.c: (1u << FW_N) - 1)


BOARD = MACHINE.with_name("board.h")


@functools.cache
def drive_can_buses(path: Path | None = None) -> tuple[tuple[str, str, str], ...]:
    """The drive buses of BOARD_DRIVE_CAN_LIST (board.h) in the core's bus order: (FDCAN instance, rx pin, tx pin), e.g.
    ("FDCAN2", "PB5", "PB6"). The bus index is the list position (bus 0 carries drive IDs 1-3). Read, never copied (a rewired
    board is one edit in board.h). KeyError: no such list."""
    text = re.sub(r"/\*.*?\*/", " ", (path or BOARD).read_text(), flags=re.S)
    m = re.search(r"#define\s+BOARD_DRIVE_CAN_LIST\b([^\n]*\\\n(?:[^\n]*\\\n)*[^\n]*)", text)
    if m is None:
        raise KeyError(f"no BOARD_DRIVE_CAN_LIST in {BOARD.name}")
    rows = re.findall(r"X\((\w+),\s*GPIO(\w),\s*GPIO_PIN_(\d+),\s*GPIO(\w),\s*GPIO_PIN_(\d+)", m.group(1))
    return tuple(
        (inst, f"P{rx_port}{rx_pin}", f"P{tx_port}{tx_pin}") for inst, rx_port, rx_pin, tx_port, tx_pin in rows
    )
