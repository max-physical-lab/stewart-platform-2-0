"""Every verb of the table is accepted in both of its envelopes: as the CLI sends it (host/client/cli.py message) and as the page sends it (the same
message stamped with its `ask` sequence, web/control/proto/cmd.js). Run through an emulated hub in this process, one command per row, each state
refusal (not claimed, drives off, no routine) is the machine's own; what this test refuses is a verb that turns down its own envelope: a field
the row's handler does not take (`unknown ask (takes ...)`: 45ec53365 made every ball verb of the page's Place/Drop/Throw/Flick/Push/Remove/Preview
fail that way, and no test said so until a cold agent did). One owner of the list: host/contract/verbtable.py, through tests/test_verbs_parity.py's
`example` (the row's usage line parsed by the generated CLI)."""

from __future__ import annotations

import os
import re
import time

import pytest
from hwc.serve.lease import Lease

from host.client import cli
from host.contract import verbs
from host.rules.opening import Opening
from host.served import reallive
from host.session import machsel
from host.session.policy import REAL_POLICY
from host.world.actions import BALL_KEYS
from tests import built
from tests.test_verbs_parity import example

SELECTED_BY = ("*.py", "tests/fixtures/verbs.json")  # any handler can start refusing a field of its own row
SCALE = float(os.environ.get("SP2_EMU_SCALE", "0.25"))
PAGE = 7
FIELD_REFUSAL = re.compile(
    r"\bunknown [\w, ]+ \(takes "
)  # host/world/actions.py check_fields: a field the action does not take
SETTLE_S = 0.04  # a refusal reaches the page's list from the command's own thread


def _rows() -> list:
    return [v for v in verbs.rows() if v.cli and "*" not in v.gui_only]


def _message(row) -> dict:
    argv, _ = example(row)
    msg = cli.message(cli.parser().parse_args(argv))
    if (
        row.type == "sim" and "a" in msg
    ):  # (the usage line's `k=v`, sampled as a=1: a ball action's own first field instead, or none)
        keys = BALL_KEYS.get(row.action, ())
        value = msg.pop("a")
        if keys:  # (an action that takes no field is sent with none)
            msg[keys[0]] = value
    return msg


@pytest.fixture(scope="module")
def hub(tmp_path_factory):
    """(live, the page's list of messages): an emulated hub with its camera, its state under a temporary directory (a save or a delete is no one's)."""
    os.environ["SP2_STATE_DIR"] = str(tmp_path_factory.mktemp("state"))
    out: list = []
    lease = Lease(REAL_POLICY)
    built.fresh_delivery()
    live = reallive.build(machsel.parse("emu"), Opening(SCALE, camera="emu", powered=True), out.append, lease)
    live.start()
    live.gate.watch(True)
    lease.take(PAGE, {"type": "claim"})
    try:
        yield live, out
    finally:
        live.stop()
        os.environ.pop("SP2_STATE_DIR", None)


def _refusals(live, out: list, msg: dict) -> list[str]:
    """What the hub said against `msg` (as the page's `refused` messages that name its type), after it was sent."""
    since = len(out)
    try:
        live.command(dict(msg), PAGE)
    except Exception as e:  # a handler that raises is a refusal the page would see as an error
        return [f"{type(e).__name__}: {e}"]
    time.sleep(SETTLE_S)
    return [
        str(m.get("message") or m.get("why") or m)
        for m in list(out)[since:]
        if m.get("type") == "refused" and m.get("re") == msg.get("type")
    ]


@pytest.mark.parametrize("envelope", ["cli", "page"])
def test_every_verb_is_accepted_in_its_envelope(hub, envelope):
    live, out = hub
    bad = []
    for n, row in enumerate(_rows(), 1):
        msg = _message(row)
        if envelope == "page":
            msg["ask"] = n  # (the page stamps every command with its sequence)
        bad += [f"{row.name} ({envelope}): {text}" for text in _refusals(live, out, msg) if FIELD_REFUSAL.search(text)]
    assert not bad, "a verb refused its own envelope:\n" + "\n".join(bad)
