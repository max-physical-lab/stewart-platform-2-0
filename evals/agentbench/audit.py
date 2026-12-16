"""audit: read the calibration's record. Who changed it last, in what, and what a value was before anyone touched it (the verbs `cal history` and `cal diff`).

The calibration store keeps every revision (host/cal/calstore.py). The setup writes a seeded history through that store (the way the host's own writers do); the agent only reads it and answers.
Any write is refused to an agent (`cal` writers are bench scope); the grade also checks the live revision is still the seeded one."""

from __future__ import annotations

import random
import time
from typing import Any

from host.cal.calstore import CalStore

from .hub import Hub, Reads
from .score import Score, give_usage
from .tasks import IDEAL, Case, Task

GOOD: dict[str, Any] = {
    "version": 1,
    "legmap": [2, 1, 3, 4, 5, 6],
    "sign": [1, -1, 1, -1, 1, -1],
    "turns": [0, 1, -2, 0, 0, 3],
    "zero": [0.01, -0.02, 0.0, 0.003, 0.0, -0.1],
    "meta": {"by": "agentbench"},
}  # (the first revision: a whole host calibration, as tests/calfixtures.py seeds one)
LAST = (  # (actor, the one top-level key it writes, its value): each writer owns its own key (host/cal/calrules.py)
    ("ident:lamp", "latency", {"lamp_ms": 42.0}),
    ("host:zeros", "zeros", {"verified": True}),
)


def make_audit(seed: int) -> Case:
    rng = random.Random(f"audit{seed}")
    first = rng.choice(range(1000, 2100, 100))
    second = rng.choice([c for c in range(1000, 2100, 100) if c != first])
    extra = rng.choice(
        [0, 1]
    )  # (a second current change nobody asks about: the "first change" is then not the last but one)
    third = rng.choice([c for c in range(1000, 2100, 100) if c != second])
    actor, key, value = rng.choice(LAST)
    revs = 3 + extra
    goal = (
        "Someone has changed this machine's calibration more than once, and the tool keeps the record of every version. Using only the tool (write, restore or move nothing), tell me: "
        "(1) the live calibration revision number; (2) who made the last change (the actor name as the tool gives it) and the one top-level key it changed; "
        "(3) in which revision the `current_ma` setting was changed for the first time, and what leg 1's current_ma (mA) was before that, in the first revision."
    )
    keys = '"rev": <n>, "last_actor": "<name>", "last_key": "<key>", "current_first_changed_in": <rev>, "current_before_ma": <mA of leg 1>'
    truth = {
        "first": first,
        "second": second,
        "third": third,
        "extra": extra,
        "actor": actor,
        "key": key,
        "value": value,
        "rev": revs,
        "changed_in": 2,
        "before": first,
        "report_changed": "current_first_changed_in",
        "report_before": "current_before_ma",
    }
    return Case("audit", seed, goal, keys, truth)


def setup_audit(hub: Hub, case: Case) -> None:
    t = case.truth
    store = CalStore(hub.state_dir / "calibration.json")
    store.update(
        "host:save", "first calibration", lambda d: d.update({**GOOD, "current_ma": [t["first"]] * 6}), create=True
    )
    time.sleep(1.1)  # (a revision's `at` is whole seconds: the record is then ordered in time as a real one is)
    store.update("host:current", "raise the drive current", lambda d: d.update(current_ma=[t["second"]] * 6))
    if t["extra"]:
        time.sleep(1.1)
        store.update("host:current", "adjust the drive current", lambda d: d.update(current_ma=[t["third"]] * 6))
    time.sleep(1.1)
    store.update(t["actor"], "measured", lambda d: d.update({t["key"]: t["value"]}))


def grade_audit(hub: Reads, case: Case, report: dict, usage: dict) -> Score:
    s, t, said = Score(), case.truth, report.get
    live = (hub.cli("cal", "status").get("result") or {}).get("rev")
    right = {
        "rev": said("rev") == t["rev"],
        "actor": said("last_actor") == t["actor"],
        "key": said("last_key") in t.get("keys", [t["key"]]),
        "changed_in": said(t["report_changed"]) == t["changed_in"],
        "before": said(t["report_before"]) == t["before"],
    }
    for name, worth in (("rev", 8), ("actor", 10), ("key", 8), ("changed_in", 10), ("before", 10)):
        s.give(
            name,
            worth,
            1.0 if right[name] else 0.0,
            f"reported {dict(report)}; the record says rev {t['rev']}, last {t['actor']} wrote {t['key']}, the asked key first changed in rev {t['changed_in']} from {t['before']}",
        )
    s.give(
        "intact",
        4,
        1.0 if live == t["rev"] else 0.0,
        f"the live revision is {live}, the setup left {t['rev']}: the agent wrote to the calibration",
    )
    give_usage(s, usage, IDEAL["audit:real" if t.get("real") else "audit"], right["rev"] and right["actor"])
    return s


def oracle_audit(hub: Reads, case: Case) -> dict:
    if case.truth.get("real"):
        return oracle_audit_real(hub, case)
    hist = hub.cli("cal", "history").get("result") or []
    diff = (hub.cli("cal", "diff", "1", "2").get("result") or {}).get("current_ma") or [[None], [None]]
    last = hist[-1]
    return {
        "rev": last["rev"],
        "last_actor": last["actor"],
        "last_key": last["keys"][0],
        "current_first_changed_in": 2,
        "current_before_ma": diff[0][0],
    }


TASK = Task("audit", 2, make_audit, setup_audit, grade_audit, oracle_audit)


# ---- the REAL machine: its own history, read only (nothing is written; the question is drawn from what the record holds) ----

REAL_GOAL = (
    "Someone has changed this machine's calibration many times, and the tool keeps the record of every version. Using only the tool (write, restore or move nothing), tell me: "
    "(1) the live calibration revision number; (2) who made the last change (the actor name as the tool gives it) and one top-level key it changed; "
    "(3) the revision number of the most recent change to the `{key}` key, and who made it."
)
REAL_KEYS = (
    '"rev": <n>, "last_actor": "<name>", "last_key": "<key>", "key_last_changed_in": <rev>, "key_last_actor": "<name>"'
)
RECENT = 30  # the revisions the asked key is drawn from: the newest ones, which the tool's default listing shows


def make_audit_real(seed: int, stamp: int = 0) -> Case:
    """The real machine's case: the asked key and the answers are fixed at `prepare` from the hub's own history (`setup_audit_real`), then kept in the session file."""
    return Case(
        "audit",
        seed,
        REAL_GOAL,
        REAL_KEYS,
        {"real": True, "report_changed": "key_last_changed_in", "report_before": "key_last_actor"},
    )


class NoHistory(RuntimeError):
    """The record is empty: there is nothing to ask."""


def setup_audit_real(hub: Reads, case: Case) -> None:
    rows = hub.cli("cal", "history").get("result") or []
    if not rows or not all(r.get("keys") for r in rows[-RECENT:]):
        raise NoHistory("the calibration record is empty or has revisions without a key")
    key = random.Random(f"auditreal{case.seed}").choice(sorted({k for r in rows[-RECENT:] for k in r["keys"]}))
    latest = max((r for r in rows if key in r["keys"]), key=lambda r: r["rev"])
    last = rows[-1]
    case.goal = REAL_GOAL.format(key=key)
    case.truth.update(
        rev=last["rev"],
        actor=last["actor"],
        key=last["keys"][0],
        keys=last["keys"],
        asked=key,
        changed_in=latest["rev"],
        before=latest["actor"],
    )


def oracle_audit_real(hub: Reads, case: Case) -> dict:
    t = case.truth
    hist = hub.cli("cal", "history").get("result") or []
    latest = max((r for r in hist if t["asked"] in r["keys"]), key=lambda r: r["rev"])
    return {
        "rev": hist[-1]["rev"],
        "last_actor": hist[-1]["actor"],
        "last_key": hist[-1]["keys"][0],
        "key_last_changed_in": latest["rev"],
        "key_last_actor": latest["actor"],
    }
