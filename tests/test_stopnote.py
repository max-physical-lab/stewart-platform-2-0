"""#777: who stopped the machine is recorded where every POWER is written, and frame.board says it while the machine is stopped."""

from host.link import stopnote
from tests.realws import emu_server, run
from tests.test_fault_matrix_emu import client, settled, status
from tests.machinestub import MachineStub

STOPPED = {"state": "stopped", "why": None, "legs": []}


class Machine(MachineStub):
    def __init__(self, last):
        super().__init__()
        self.link = type("Link", (), {"stopped": last})()


def test_the_first_stop_since_the_machine_was_driven_is_the_one_recorded():
    with stopnote.author(stopnote.client("agent", "alice")):
        last = stopnote.written(None, "stop", 12.0)
    with stopnote.author(stopnote.client("gui", None)):
        assert stopnote.written(last, "stop", 13.0) is last  # (already stopped: the second press did not do it)
    assert stopnote.written(last, "release", 14.0) is last
    for action in ("enable", "clear"):
        assert stopnote.written(last, action, 15.0) is None, action
    said = stopnote.noted(STOPPED, Machine(last))
    assert (said["cause"], said["why"]) == ("agent", "stopped by an agent 'alice' (power stop) at t=12.0 s")


def test_a_stop_nobody_claimed_is_the_hosts_own():
    last = stopnote.written(None, "stop", 1.0)
    assert last is not None and (last.cause, last.by) == stopnote.HOST and last.cause == "host"
    assert stopnote.client("gui", None) == ("playground", "the playground (power stop)")


def test_only_a_stopped_board_says_who():
    last = stopnote.Stop("agent", "x", 1.0)
    for state in ("on", "off", "tripped"):
        board = {"state": state, "why": None, "legs": []}
        assert stopnote.noted(board, Machine(last)) == board, state
    assert (
        stopnote.noted({"state": "no_board", "why": "w", "legs": []}, object())["why"] == "w"
    )  # (no session: no link)
    assert stopnote.noted(STOPPED, Machine(None)) == STOPPED


def test_status_names_the_client_that_pressed_stop_on_the_emulated_machine():
    async def body() -> str:
        async with emu_server(scale=1.0) as (c, _hub, live):
            port = c.port
            assert port is not None
            await settled(port, live.session.clock, 60.0, lambda s: "power enable" in s["next"])
            assert (await client(port, "--who alice power enable"))["ok"]
            assert (await client(port, "--who bob power stop"))["ok"]
            stopped = (await status(port))["stopped"]
            assert stopped["cause"] == "agent", stopped
            return stopped["why"]

    said = run(body(), timeout=300)
    assert said.startswith("stopped by an agent 'bob' (power stop) at t="), said
