"""Round 18 #214: the write-path guard's verdict on synthetic sources. Each case pins one thing the scanner must see (a same-module helper, a
self./eng. method call, an alias, functools.partial, a store receiver) and one it must NOT take as a guard (a `.check(` that is not the
admission helper's `commit`, or an epoch that is not handed on). The scanner's limits are documented in test_write_path_guard.py."""

from __future__ import annotations

import ast

import pytest

from tests.test_write_path_guard import closed, direct, unit_defs


def _verdict(src: str, name: str) -> tuple[bool, bool]:
    units = {n.name: n for n in unit_defs(ast.parse(src))}
    facts = {n: direct(node) for n, node in units.items()}
    return closed(name, facts, frozenset())


@pytest.mark.parametrize(
    "src, expect",
    [
        # a same-module helper's primitive is the caller's write (closure over callees)
        ("def w():\n    helper()\ndef helper():\n    save_zero()\n", (True, False)),
        # the guard reached through a helper the caller hands its epoch to
        (
            "def w(epoch):\n    g(epoch)\ndef g(epoch):\n    stops.commit(epoch, self_lock, lambda: 0)\n    save_zero()\n",
            (True, True),
        ),
        # a caller that passes no epoch is not guarded by its callee's commit
        (
            "def w(epoch):\n    g()\ndef g(epoch):\n    stops.commit(epoch, self_lock, lambda: 0)\n    save_zero()\n",
            (True, False),
        ),
        # an injected writer called through an attribute (Engine.persist_zero, #214) is a write
        ("def w(eng):\n    eng.persist_zero(eng, [0], [0.0])\n", (True, False)),
        # a store held on an attribute (self._cs) is a store receiver (#214)
        ("class C:\n    def w(self):\n        self._cs.restore(1, 'a', 'b', expect_rev=2)\n", (True, False)),
        # self./eng. method calls resolve to the persisting primitive by name
        ("class C:\n    def w(self):\n        self.save_zero()\n", (True, False)),
        ("def w(eng):\n    eng.zero_apply()\n", (True, False)),
        # aliases and functools.partial of a primitive
        ("def w():\n    f = save_zero\n    f()\n", (True, False)),
        ("import functools\ndef w():\n    functools.partial(save_zero, 1)()\n", (True, False)),
        # a store write needs a store receiver: dict.update is not a write
        ("def w(d):\n    d.update({})\n", (False, False)),
        ("def w(store):\n    store.update('a', 'b', f)\n", (True, False)),
        # a commit that names no writer's lock is not a guard (round 19 #221: the admission takes the lock it is given)
        ("def w(stops, epoch):\n    stops.commit(epoch, lambda: 0)\n", (True, False)),
        # `.check(` is not a guard: only the admission helper's `commit` guards
        ("def w(stops, epoch):\n    stops.check(epoch)\n    save_zero()\n", (True, False)),
        ("def w(stops, epoch):\n    stops.commit(epoch, self_lock, lambda: 0)\n", (True, True)),
        # round 20: an epoch= hand-off alone does not guard: a callee in another module is not seen here, so it is no guard
        ("def w(epoch):\n    other.trim(epoch=epoch)\n    save_zero()\n", (True, False)),
    ],
)
def test_the_guard_verdict_on_synthetic_sources(src, expect):
    assert _verdict(src, "w") == expect, src


def test_an_epoch_handoff_to_a_guarded_name_in_another_module_guards_only_when_named_guarded():
    """Mutant (round 20): the cross-module hand-off is credited by name ONLY when that name is a guarded unit; the same call to an
    unguarded name (or one the scan does not know) is not a guard."""
    src = "def w(epoch):\n    other.trim(epoch=epoch)\n    save_zero()\n"
    units = {n.name: n for n in unit_defs(ast.parse(src))}
    facts = {n: direct(node) for n, node in units.items()}
    assert closed("w", facts, frozenset(), frozenset({"trim"})) == (True, True)
    assert closed("w", facts, frozenset(), frozenset({"other"})) == (True, False)
    assert closed("w", facts, frozenset(), frozenset()) == (True, False)
