"""#626's fault matrix, run as a cold agent runs it: a hub on the emulated G474, one fault per cell, and `host.client` as the only hands.

The agent reads `status`, runs the first command of its `next`, reads again, until the machine is on with no fault. It knows nothing else: a cell
fails when a faulted machine names no cause, names no command, or the commands named do not lead back. Each cell prints one `MATRIX` line (what
the report said, what was run, link s to healthy): `jobdesk test tests/test_fault_matrix_emu.py -m '' -s` is the table (slow tier: twelve
hubs, minutes each).

The fault is injected on the emulator's stdin (host/emu/emulator.py), which no agent has; everything after it goes through the client."""

from __future__ import annotations

import asyncio
import contextlib
import io
import json

import pytest

from host.client import cli
from tests.realws import emu_server, run
from tests.waiting import Budget

pytestmark = pytest.mark.slow

HURT_S = 1.5  # link s the fault stands before it is looked at
HEAL_S = 20.0  # link s a command gets to show its end, and a machine that names no command to find its own way
# link s after the cause is removed for the machine to come back by itself: past what the hub does alone, the supply fed again after its
# off-dwell (3 s) and the drives' power-up (2.5 s). Of the cells here, a machine that comes back alone is back within 1 s.
ALONE_S = 10.0
STEPS = 14  # commands an agent gets: six reboots, a release, an enable and margin
TRANSIENT = ("booting", "enabling", "clearing", "releasing", "stopping")  # states that end by themselves

# name: (injected, removed after HURT_S). `cli:` is a client command, anything else a line on the emulator's stdin.
CELLS: dict[str, tuple[list[str], list[str]]] = {
    "mute_1_leg": (["fault 1 mute"], ["fault 1 mute off"]),
    "mute_one_bus": ([f"fault {i} mute" for i in (0, 1, 2)], [f"fault {i} mute off" for i in (0, 1, 2)]),
    "mute_6_legs": ([f"fault {i} mute" for i in range(6)], [f"fault {i} mute off" for i in range(6)]),
    "lose_enable": (["fault 2 lose_enable"], []),
    "g474_reboot": (["reboot 3"], []),
    "supply_cut_restored": (["cli:power motor off"], ["cli:power motor on"]),
    "supply_left_off": (["cli:power motor off"], []),
    "trip": (["fault 2 trip"], []),
    "frozen_f5": (["fault 1 frozen_f5"], ["fault 1 frozen_f5 off"]),
    "drive_restart": (["fault 1 restart"], []),
    "turn_flip": (["fault 1 turn 1"], []),
    "can_errors": (["ec 0 200 200", "ec 1 200 200"], ["ec 0 0 0", "ec 1 0 0"]),
    "dark_start": ([], []),  # no fault: the hub opens with the motor supply off, as the bench does
}


def _command(argv: list[str]) -> tuple[str, int]:
    out = io.StringIO()
    with contextlib.redirect_stdout(out):
        try:
            cli.main(argv)
        except SystemExit as e:
            return out.getvalue(), int(e.code or 0)
    return out.getvalue(), 0


# the cells of tests/test_fault_matrix_supply_emu.py: a file is what a lane or a cloud machine is given, and all thirteen are minutes too long
SUPPLY = ("g474_reboot", "supply_cut_restored", "supply_left_off", "dark_start", "mute_6_legs", "mute_one_bus")


async def client(port: int, command: str) -> dict:
    """`host.client --hub emu:<port> <command>`, its command line run in this process on a thread (a process of its own spends over a
    second importing, dozens of times a cell): the one document it ends with, and its exit code as `rc`."""
    out, rc = await asyncio.to_thread(_command, ["--hub", f"emu:{port}", *command.split(), "--full"])
    lines = out.strip().splitlines()
    assert lines, f"{command}: no document (rc {rc})"
    return {**json.loads(lines[-1]), "rc": rc}


def healthy(s: dict) -> bool:
    return s["power"] == "on" and not s["fault"] and not s.get("lost") and not s.get("held")


def seen(s: dict) -> dict:
    """What the report says, without what never matters here."""
    return {k: s[k] for k in ("power", "drives", "fault", "next", "lost", "held", "waiting", "zeros") if s.get(k)}


async def status(port: int) -> dict:
    doc = await client(port, "status")
    assert doc["ok"], doc
    return doc["state"]


async def settled(port: int, clock, seconds: float, until=lambda s: s["power"] not in TRANSIENT) -> dict:
    """The status once `until` holds, or the last one after `seconds` of link time."""
    end, wall = clock.now() + seconds, Budget(seconds * 8 + 60)
    s = await status(port)
    while not until(s) and clock.now() < end and not wall.out():
        await asyncio.sleep(0.25)
        s = await status(port)
    return s


async def follow_next(port: int, clock, s: dict) -> tuple[dict, list[str]]:
    """The cold agent: the first command `next` names, until healthy or it names none. -> (the last status, what was run). It gives up when the
    same command has left the same report twice over (`next` leads in a circle)."""
    ran: list[str] = []
    left: list[tuple] = []
    while not healthy(s) and len(ran) < STEPS:
        if not s["next"]:  # (a machine that still finds its own way, e.g. a reprobe under way, is waited for once)
            s = await settled(port, clock, HEAL_S, lambda s: healthy(s) or bool(s["next"]))
            if not s["next"]:
                break
            continue
        command = s["next"][0].removesuffix(" (once off)").removesuffix(" (once at rest)")
        doc = await client(port, command)
        ran.append(command if doc["ok"] else f"{command} -> {doc['error']['code']}: {doc['error']['message']}")
        sent = clock.now()
        s = await settled(
            port, clock, HEAL_S, lambda s, sent=sent: s["power"] not in TRANSIENT and clock.now() >= sent + HURT_S
        )
        print(f"STEP {ran[-1]} => {json.dumps(seen(s), ensure_ascii=False)}", flush=True)
        now = (ran[-1], s["power"], s["fault"], tuple(s["next"]))
        if left.count(now) >= 2:
            break
        left.append(now)
    return s, ran


async def inject(live, port: int, lines: list[str]) -> None:
    for line in lines:
        if line.startswith("cli:"):
            doc, wall = await client(port, line.removeprefix("cli:")), Budget(60.0)
            while (
                not doc["ok"] and "off-dwell" in doc["error"]["message"] and not wall.out()
            ):  # (the supply stays off 3 s at least)
                await asyncio.sleep(1.0)
                doc = await client(port, line.removeprefix("cli:"))
            assert doc["ok"], f"{line}: {doc}"
        else:
            live.session.emulator.command(line)


async def cell(name: str) -> dict:
    hurt, mend = CELLS[name]
    async with emu_server(scale=1.0, dark=name == "dark_start") as (c, _hub, live):
        port = c.port
        assert port is not None
        clock = live.session.clock
        if name != "dark_start":
            first = await settled(port, clock, 60.0, lambda s: "power enable" in s["next"])
            s, ran = await follow_next(port, clock, first)
            assert healthy(s), f"{name}: the fed machine did not come on before the fault: {seen(s)} after {ran}"
        await inject(live, port, hurt)
        await asyncio.sleep(HURT_S)
        during = await status(port)
        print(f"DURING {json.dumps(seen(during), ensure_ascii=False)}", flush=True)
        await inject(live, port, mend)
        t0 = clock.now()
        # (a fault shows a moment after its cause: a cell that must stay healthy is watched a while, one that faulted the whole window)
        s = await settled(
            port, clock, ALONE_S if not healthy(during) else 5.0, lambda s: not healthy(during) and healthy(s)
        )
        alone = healthy(s)
        after = seen(s)
        s, ran = await follow_next(port, clock, s)
        return {
            "cell": name,
            "during": seen(during),
            "after_removal": after,
            "healed_alone": alone,
            "ran": ran,
            "back": healthy(s),
            "link_s": round(clock.now() - t0, 1),
            "end": seen(s),
        }


# faults whose drives keep their enable (#953: a fault holds, never lets go) and whose way back is the Enable `next` names first, no release
RESUMED = ("frozen_f5", "trip")


def comes_back(name: str) -> None:
    """The cell `name`, judged."""
    row = run(cell(name), timeout=600)
    print("MATRIX " + json.dumps(row, ensure_ascii=False))
    assert row["back"], f"{name}: not back by `next`: ran {row['ran']}, ends {row['end']}"
    if name in RESUMED:
        assert "power release" not in row["ran"], f"{name}: the way back went through a release: {row['ran']}"
    refused = [c for c in row["ran"] if " -> " in c]
    assert not refused, f"{name}: `next` named a command that was refused (#678, #680): {refused}"
    for s in (row["during"], row["after_removal"]):
        if s["power"] != "on" or s.get("fault"):
            assert s.get("fault") or s.get("lost") or s.get("waiting") or s["power"] in ("off", "stopped"), (
                f"{name}: no cause said: {s}"
            )
            assert s.get("next") or s["power"] in TRANSIENT, f"{name}: no command named: {s}"


@pytest.mark.parametrize("name", [n for n in CELLS if n not in SUPPLY])
def test_an_agent_that_follows_next_gets_the_machine_back(name):
    comes_back(name)
