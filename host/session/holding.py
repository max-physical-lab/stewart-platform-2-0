"""Who has the bench: the one hold record of a machine, a file in its hub's state directory.

The hub's lease (host/session/leasing.py) says which connection drives this moment and lapses after seconds of silence; a hold says whose the
bench is for a whole window, across the many connections of one operator and across a hub restart. It is a file, not the hub's memory, because
some bench work needs the hub stopped (flashing the G474, a deploy): those tools read the same record (`python -m host.session.holding check`)
and refuse anyone but the holder. Nothing else records who is using the bench.

A hold lives while both hold: `now < expires` (the holder's process renews it; before stopping the hub it renews for longer) and
`now - used < idle_s` (`used`: the holder's last command, carried by the renewals). Times are wall-clock seconds: several processes read them.
"""

from __future__ import annotations

import argparse
import json
import os
import sys
import time
from dataclasses import asdict, dataclass, replace
from pathlib import Path
from urllib.parse import quote

from core import durable, paths
from host.cal.calhist import flock
from host.contract.verbs import SCOPES, admits

FILE = "hold.json"
TTL_S = 15.0  # s a renewal carries a hold: a holder that died lets go this soon
IDLE_S = 600.0  # s without the holder's command after which the hold ends (an analysis between two trials is often over 5 min)
LOCK_WAIT_S = 2.0
ENV = "SP2_HOLD"  # the holder's id, in the environment of what it runs
REFUSED = 3  # `check`: somebody else has the bench, or the caller holds it with a narrower scope than the tool needs
FULL = SCOPES[0]  # a hold's scope unless it says narrower (host/contract/verbs.py SCOPES): every verb


@dataclass(frozen=True)
class Hold:
    id: str  # what the holder presents: not a secret, a name nobody else would use by accident
    who: str
    why: str
    since: float
    expires: float
    used: float  # the holder's last command
    idle_s: float = IDLE_S
    scope: str = FULL  # which verbs the holder's connections may send (verbs.admits): a record without one is a full hold

    def live(self, now: float) -> bool:
        return now < self.expires and now - self.used < self.idle_s

    def public(self, now: float) -> dict:
        """What everybody may see (/api/deploy, a board): everything but the id."""
        row = {k: v for k, v in asdict(self).items() if k not in ("id", "used")}
        return row | {"until": min(self.expires, self.used + self.idle_s), "idle_for_s": round(now - self.used, 1)}


class Held(Exception):
    """Somebody else has the bench; str() says who, why and how to get it."""


def record_path() -> Path:
    return paths.state_dir() / FILE


def refusal(hold: Hold, now: float) -> str:
    left = max(0.0, min(hold.expires, hold.used + hold.idle_s) - now)
    return (
        f"the bench is held by {hold.who} ({hold.why}), for at least {left:.0f} s more: queue for it with "
        "`jobdesk real -- sh <script>`, or `jobdesk real --id NAME` for a window of your own (it returns once you hold the bench: then SP2_HOLD=NAME)"
    )


def scope_refusal(hold: Hold, v) -> str | None:
    """Why the hold's own connections may not send this row: "outside_scope: …" naming the scope, the row and what to do; None: admitted."""
    if admits(hold.scope, v):
        return None
    return (
        f"outside_scope: {v.name} is outside this hold's scope `{hold.scope}` (it admits the verbs of scope `{hold.scope}`: the motion, observe and routine verbs); "
        f"it needs a hold of scope `{FULL}` (`jobdesk real` without --scope)"
    )


def read(path: Path, now: float | None = None) -> Hold | None:
    """The live hold, or None (none, or it ran out). An unreadable record raises: an unknown holder is not a free bench."""
    try:
        text = path.read_text()
    except FileNotFoundError:
        return None
    hold = Hold(**json.loads(text))
    return hold if hold.live(time.time() if now is None else now) else None


def _write(path: Path, hold: Hold) -> Hold:
    path.parent.mkdir(parents=True, exist_ok=True)
    durable.replace_file(path, json.dumps(asdict(hold)).encode())
    return hold


def _locked(path: Path, tag: str):
    return flock(path.with_name(path.name + ".lock"), LOCK_WAIT_S, f"{os.getpid()} {tag}")


def take(path: Path, hold_id: str, who: str, why: str, *, ttl_s: float = TTL_S, idle_s: float = IDLE_S, now: float | None = None, scope: str = FULL) -> Hold:
    """The bench for `hold_id`; Held when it is another's. Taking one's own hold again renews it, with the scope it was taken with: a narrower hold is never
    widened by the connections it admits (they share its id), a window that needs the wider one lets it go and takes a new one."""
    if scope not in SCOPES:
        raise ValueError(f"hold: scope {scope!r}: one of {SCOPES}")
    with _locked(path, "take"):
        now = time.time() if now is None else now
        old = read(path, now)
        if old and old.id != hold_id:
            raise Held(refusal(old, now))
        if old and old.scope != scope:
            raise Held(f"the hold's scope is {old.scope}, it cannot become {scope}: let it go and take a new one")
        since = old.since if old else now
        return _write(path, Hold(hold_id, who, why, since, now + ttl_s, now, idle_s, scope))


def renew(path: Path, hold_id: str, *, ttl_s: float = TTL_S, used: float | None = None, now: float | None = None) -> Hold:
    """Carry one's hold `ttl_s` further, with the time of the holder's last command (None: no news). Held when it is no longer one's own:
    it ran out, or was let go, and the holder must hear that rather than get a new one."""
    with _locked(path, "renew"):
        now = time.time() if now is None else now
        old = read(path, now)
        if old is None or old.id != hold_id:
            raise Held("the hold ran out or was let go" if old is None else refusal(old, now))
        return _write(path, replace(old, expires=now + ttl_s, used=max(old.used, used or old.used)))


def release(path: Path, hold_id: str | None = None) -> bool:
    """Let the bench go: one's own hold, or whoever's (`hold_id` None: a person taking it over). True when a live hold ended."""
    with _locked(path, "release"):
        old = read(path)
        if old is None or (hold_id is not None and old.id != hold_id):
            return False
        path.unlink()
        return True


def shown() -> dict | None:
    """/api/deploy `hold`: the live hold as everybody may see it; an unreadable record says so."""
    now = time.time()
    try:
        hold = read(record_path(), now)
    except (OSError, ValueError, TypeError) as e:
        return {"error": f"{type(e).__name__}: {e}"}
    return hold.public(now) if hold else None


def ws_url(base: str) -> str:
    """The hub's socket for an agent; a holder's processes name their hold (SP2_HOLD), which is what lets their commands through."""
    hold = os.environ.get(ENV)
    return base.rstrip("/") + "/ws?role=agent" + (f"&hold={quote(hold)}" if hold else "")


def main(argv: list[str] | None = None) -> int:
    """`check`: 0 when nobody holds the bench or the caller does (SP2_HOLD) with a full scope, else why and REFUSED. For what works with the hub stopped."""
    ap = argparse.ArgumentParser(prog="python -m host.session.holding", description=main.__doc__)
    ap.add_argument("verb", choices=("check", "show"))
    args = ap.parse_args(argv)
    now = time.time()
    hold = read(record_path(), now)
    if args.verb == "show":
        print(json.dumps(hold.public(now) if hold else None))
        return 0
    if hold is None:
        return 0
    if hold.id == os.environ.get(ENV):
        if hold.scope == FULL:
            return 0
        print(f"outside_scope: this hold's scope is `{hold.scope}`, and what works with the hub stopped needs `{FULL}`", file=sys.stderr)
        return REFUSED
    print(refusal(hold, now), file=sys.stderr)
    return REFUSED


if __name__ == "__main__":
    sys.exit(main())
