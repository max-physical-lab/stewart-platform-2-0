"""Every command kind host/commands.py dispatches is one host/policy.py admits: a kind missing from
policy.KINDS is refused as unknown before it reaches the inbox (Return's aim was, at d96e5c7)."""
import ast
from pathlib import Path

from host.verbs import message_types

KINDS = message_types()

ROOT = Path(__file__).resolve().parents[1]


def dispatched() -> set[str]:
    tree = ast.parse((ROOT / "host/commands.py").read_text())
    run = next(n for n in tree.body if isinstance(n, ast.FunctionDef) and n.name == "apply")
    kinds = set()
    for node in ast.walk(run):
        if isinstance(node, ast.Compare) and isinstance(node.left, ast.Name) and node.left.id == "kind":
            kinds |= {c.value for c in node.comparators if isinstance(c, ast.Constant) and isinstance(c.value, str)}
    return kinds


def test_every_dispatched_kind_is_admitted():
    kinds = dispatched()
    assert kinds, "found no `kind == ...` branches in host/commands.py"
    assert kinds <= KINDS, f"commands.py handles kinds gate.py refuses: {sorted(kinds - KINDS)}"
