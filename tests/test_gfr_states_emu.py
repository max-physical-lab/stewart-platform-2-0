"""Reader's probe of #2026 (throwaway): every state a drive can be silent in, the drive NOT mended until late. Prints what the hub offers and
what becomes of each offered command. `-m '' -s`."""

from __future__ import annotations

import asyncio
import json
import time

import pytest

from tests.realws import emu_server, run
from tests.test_fault_matrix_emu import client, follow_next, healthy, seen, settled, status

pytestmark = pytest.mark.slow

M1, U1 = ["emu:fault 1 mute"], ["emu:fault 1 mute off"]
BUS = [f"emu:fault {i} mute" for i in (0, 1, 2)]
ALL6 = [f"emu:fault {i} mute" for i in range(6)]


def off(xs):
    return [x + " off" for x in xs]


CYCLE = ["cli:power motor off", "wait:4", "show", "cli:power motor on", "wait:9", "show"]
S = {
    # one drive silent for good, from on: what is offered, does it end, what the supply cycle nobody names does
    "one_leg": M1 + ["wait:2", "show", "follow:4", "cli:power reboot 1", "cli:cal recalibrate", "wait:3", "show", *CYCLE, "follow:3"]
    + U1 + ["wait:3", "show", "follow:12", "show"],
    "one_bus": BUS + ["wait:2", "show", "follow:3", *CYCLE, "follow:3"] + off(BUS) + ["wait:3", "show", "follow:14", "show"],
    "all_six": ALL6 + ["wait:2", "show", "follow:3", *CYCLE, "follow:3"] + off(ALL6) + ["wait:3", "show", "follow:14", "show"],
    # supply cycled with one cable out: its boot fails
    "boot_failed": ["cli:power release", "wait:1", "cli:power motor off", "wait:4", *M1, "cli:power motor on", "wait:9", "show", "follow:3",
                    "cli:power reboot 1", "show", "cli:power motor off", "wait:4", "show", *U1, "cli:power motor on", "wait:9", "show", "follow:12", "show"],
    "board_reset": M1 + ["wait:2", "emu:reboot 3", "wait:1", "show", "wait:8", "show", "follow:3"] + U1 + ["wait:3", "show", "follow:12", "show"],
    # the answering drive's reboot, asked twice
    "twice": M1 + ["wait:2", "cli:power release", "emu:fault 1 restart"] + U1
    + ["wait:1.2", "show", "cli:power reboot 1", "cli:power reboot 1", "show", "wait:4", "show", "follow:6", "show"],
    # it answers, is reported, falls silent, and is rebooted within the board's 0.7 s window
    "falls_silent": M1 + ["wait:2", "cli:power release", "emu:fault 1 restart"] + U1
    + ["wait:1.2", "show", *M1, "direct:1", "wait:1.5", "show", "follow:3", "cli:power reboot 1"] + U1 + ["wait:2", "show", "follow:10", "show"],
    # the reboot of a drive that never answers, sent past the rules (what the hub did before)
    "old_reboot": M1 + ["wait:2", "cli:power release", "wait:1", "show", "direct:1", "wait:1.5", "show", "follow:3"]
    + U1 + ["wait:2", "show", "follow:10", "show"],
    "while_on": ["cli:power reboot 1", "cost", "show"],
    # the same through the hub's own verb (run on the code before the change)
    "verb_reboot": M1 + ["wait:2", "cli:power release", "wait:1", "show", "cli:power reboot 1", "wait:1.5", "show", "follow:3"]
    + U1 + ["wait:2", "show", "follow:10", "show"],
}


async def show(live, port, note="") -> dict:
    from host.served import realframe

    s = await status(port)
    f = await asyncio.to_thread(realframe.frame, live)
    m = live.session.machine
    out = seen(s)
    if isinstance(out.get("waiting"), dict):
        w = out["waiting"]
        out["waiting"] = {k: w.get(k) for k in ("legs", "next", "turns")}
    print("SHOW", note, json.dumps({**out, "frame.next": f["host"]["power"]["next"], "board": f["board"], "reboot": f["power_can"]["reboot"],
          "release": f["power_can"]["release"], "back": m.status().back, "qok": int(m.qok), "motor": m.motor_supply()}, ensure_ascii=False, default=str), flush=True)
    return s


async def scenario(name: str) -> None:
    async with emu_server(scale=1.0) as (c, _hub, live):
        port, clock = c.port, live.session.clock
        first = await settled(port, clock, 60.0, lambda s: "power enable" in s["next"])
        s, ran = await follow_next(port, clock, first)
        assert healthy(s), (seen(s), ran)
        for step in S[name]:
            kind, _, arg = step.partition(":")
            print(f"[{name} {clock.now():.1f}] {step}", flush=True)
            if kind == "emu":
                live.session.emulator.command(arg)
            elif kind == "wait":
                end = clock.now() + float(arg)
                while clock.now() < end:
                    await asyncio.sleep(0.05)
            elif kind == "show":
                await show(live, port, name)
            elif kind == "cli":
                d = await client(port, arg)
                print("  ->", "ok" if d["ok"] else f"{d['error']['code']}: {d['error']['message']}", flush=True)
            elif kind == "direct":
                try:
                    r = await asyncio.to_thread(live.session.machine.power, "reboot", int(arg))
                    print("  -> board took it:", r, flush=True)
                except Exception as e:  # noqa: BLE001
                    print("  -> board refused:", type(e).__name__, e, flush=True)
            elif kind == "cost":
                m, n = live.session.machine, 2000
                t = time.perf_counter()
                for _ in range(n):
                    m.status().back  # noqa: B018
                print(f"  -> Status.back: {(time.perf_counter() - t) / n * 1e6:.1f} us a read", flush=True)
            elif kind == "follow":
                import tests.test_fault_matrix_emu as fm

                keep, fm.STEPS = fm.STEPS, int(arg)
                heal, fm.HEAL_S = fm.HEAL_S, 6.0
                try:
                    s, ran = await follow_next(port, clock, await status(port))
                finally:
                    fm.STEPS, fm.HEAL_S = keep, heal
                print("  -> followed:", json.dumps(ran, ensure_ascii=False), "healthy" if healthy(s) else "NOT healthy", flush=True)


@pytest.mark.parametrize("name", list(S))
def test_state(name):
    run(scenario(name), timeout=280)
