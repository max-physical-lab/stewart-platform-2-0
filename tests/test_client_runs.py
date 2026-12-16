"""host.client's runs and trials (host/client/cli.py, host/client/trials.py): a routine run, a trial's verdict, the disturbances, and how a command ends
(one document, one exit code). A fake Client: no server."""

import json
from typing import cast

import pytest

from host.client import cli, trials
from host.client.api import Client, Refused
from host.client.envelope import Fail
from tests.client_box import Runner, ended_with, install, refused


@pytest.fixture
def fake(monkeypatch):
    return install(monkeypatch)


def test_a_routine_run_waits_for_its_recording_and_prints_the_name_the_host_gave_it(capsys):
    c = Runner({"name": "wobble-1207120000", "kind": "script", "t": 1.0})
    done = trials.run_script(
        cast(Client, c), {"type": "script", "routine": "wobble"}, 5.0
    )  # (no --record: the host stamped the name)
    assert c.waited == ["wobble-1207120000"] and done["recorded"]["name"] == "wobble-1207120000"
    assert c.let == []  # (#840: the script is over, so the lease is let go before the wait for its recording)
    said = capsys.readouterr()
    assert (
        said.out == "" and json.loads(said.err.splitlines()[0])["elapsed"] == 1.0
    )  # (progress is stderr's: stdout is the document's, #791)
    c = Runner(
        {"name": "morning", "kind": "session", "t": 9.0}
    )  # a session recording holds the run: no bundle of its own to wait for
    done = trials.run_script(cast(Client, c), {"type": "script", "routine": "wobble"}, 5.0)
    assert c.waited == [] and done["session_recording"] == "morning" and "recorded" not in done
    c = Runner(None)
    trials.run_script(
        cast(Client, c), {"type": "script", "routine": "wobble", "record": "mine"}, 5.0
    )  # `--record ID`: that name
    assert c.waited == ["mine"]


def test_a_run_that_was_stopped_is_a_failure_that_keeps_what_it_did():
    class Stopped(Runner):
        def wait_recorded(self, name, timeout=60.0):  # (a Stop came mid-run: the recording says how it ended)
            return {"name": name, "samples": 7, "ended": "stopped", "tracking": {"secs": 1.9}}

    c = Stopped({"name": "wobble-1207120000", "kind": "script", "t": 1.0})
    with pytest.raises(Fail) as e:
        trials.run_script(cast(Client, c), {"type": "script", "routine": "wobble"}, 5.0)
    kept = cast(dict, e.value.result)
    assert e.value.code == "failed" and "stopped" in e.value.message and kept["recorded"]["ended"] == "stopped"
    assert kept["score"] == {"secs": 1.9}  # (the score of the part it played stays)


def test_a_trial_that_did_not_pass_is_a_failure_that_keeps_the_balls_score():
    score = {"held_s": 1.2, "ball_mm": {"max": 90.0, "rms": 40.0}}

    class Trial:
        trials: list = []

        def let_go(self):
            pass

        def command(self, msg, until=None, timeout=5.0):
            checks = [{"name": "ball held at its target", "value": 1.2, "limit": 3.0, "ok": False}]
            self.trials.append({"type": "trial", "ok": False, "checks": checks, "score": score})

        def wait_for(self, pred, timeout=20.0):
            return True

    with pytest.raises(Fail) as e:
        trials.run_trial(cast(Client, Trial()), {"type": "mode", "mode": "balance", "secs": 10}, 5.0)
    kept = cast(dict, e.value.result)
    assert kept["score"] == score and "score" not in kept["trial"] and "ball held at its target" in e.value.message


def test_disturbances_stay_inside_the_reach_and_are_the_same_every_run():
    from host.served.realtarget import APPROACH_MM

    points = [trials.disturbance(n) for n in range(24)]
    assert points == [trials.disturbance(n) for n in range(24)]
    assert max((x**2 + y**2) ** 0.5 for x, y in points) <= 140 - 20 - APPROACH_MM
    assert len({(x > 0, y > 0) for x, y in points[:4]}) >= 3  # (the directions spread)


def test_disturb_sends_the_target_out_and_back_until_the_trial_ends():
    class Trial:
        def __init__(self):
            self.sent, self.waits = [], 0

        def wait_until(self, over, timeout):
            self.waits += 1
            return self.waits > 4  # (two rounds: the period, the way out; then the trial is over)

        def command(self, msg):
            self.sent.append((msg["x"], msg["y"]))

    c = Trial()
    trials.disturb_loop(cast(Client, c), 6.0, lambda: c.waits > 4)
    assert c.sent == [trials.disturbance(0), (0.0, 0.0), trials.disturbance(1), (0.0, 0.0)]

    c = Trial()  # a trial at a point is brought back to that point
    trials.disturb_loop(cast(Client, c), 6.0, lambda: c.waits > 4, (20.0, -10.0))
    assert c.sent == [trials.disturbance(0), (20.0, -10.0), trials.disturbance(1), (20.0, -10.0)]

    c = Trial()  # --steps: each point is held till the next, no way back
    trials.disturb_loop(cast(Client, c), 6.0, lambda: c.waits > 4, stay=True)
    assert c.sent == [trials.disturbance(n) for n in range(4)]


def test_at_is_a_field_of_the_mode_request():
    msg = cli.message(cli.parser().parse_args(["mode", "balance", "--secs", "12", "--at", "20,-10"]))
    assert msg["at"] == [20.0, -10.0] and msg["secs"] == 12.0
    assert "at" not in cli.message(cli.parser().parse_args(["mode", "balance", "--secs", "12"]))
    with pytest.raises(SystemExit):  # (one number: usage)
        cli.parser().parse_args(["mode", "balance", "--at", "20"])


def test_disturb_is_only_for_a_timed_balance_trial(fake, capsys):
    assert "--disturb" in refused(capsys, ["mode", "idle", "--disturb", "8"])
    assert (
        fake.made[-1].claims == 0 and fake.made[-1].sent == []
    )  # (#641: a refusal that needs no hub came before the claim)


def test_a_pair_cannot_replace_the_verbs_own_fields(fake, capsys):
    doc = ended_with(
        capsys, ["sim", "place", "type=power"], 64
    )  # (#641: the gate and the dispatch read what the row says)
    assert doc["error"]["code"] == "usage" and "type" in doc["error"]["message"] and not fake.made
    assert "action" in ended_with(capsys, ["sim", "place", "action=reset", "a=1"], 64)["error"]["message"]
    cli.main(["sim", "place", "height=50"])  # (a parameter of the action: taken as before)
    assert fake.made[-1].sent[-1]["height"] == 50.0 and fake.made[-1].sent[-1]["type"] == "sim"


def test_ctrl_c_a_surprise_and_a_lost_hello_each_end_with_the_one_document(fake, capsys, monkeypatch):
    def boom(exc):
        def command(self, msg, until=None, timeout=5.0):
            raise exc

        return command

    monkeypatch.setattr(fake, "command", boom(KeyboardInterrupt()))
    doc = ended_with(capsys, ["mode", "idle"], 130)
    assert (
        doc["ok"] is False
        and doc["error"]["code"] == "interrupted"
        and "lease is let go" in doc["error"]["message"]
        and "state" in doc
    )
    monkeypatch.setattr(fake, "command", boom(KeyError("pose")))
    doc = ended_with(capsys, ["mode", "idle"], 70)
    assert doc["error"]["code"] == "internal" and "KeyError" in doc["error"]["message"]
    bare = object.__new__(Client)  # a client that was never told hello
    bare.hello_msg = None
    with pytest.raises(ConnectionError, match="no hello"):
        bare.hello()


def test_an_out_file_that_cannot_be_written_is_a_usage_error_before_the_hub_is_asked(fake, capsys, tmp_path):
    doc = ended_with(capsys, ["runs", "tape", "x", "--out", str(tmp_path / "no" / "such" / "x.gz")], 64)
    assert (
        doc["error"]["code"] == "usage"
        and "does not exist" in doc["error"]["message"]
        and "no/such" in doc["error"]["message"]
    )
    locked = tmp_path / "ro"
    locked.mkdir()
    locked.chmod(0o500)
    try:
        assert (
            "not writable"
            in ended_with(capsys, ["runs", "tape", "x", "--out", str(locked / "x.gz")], 64)["error"]["message"]
        )
    finally:
        locked.chmod(0o700)


class _NoRecording:
    """A trial whose recording never comes (#636): its verdict is already in `trials`, `wait_recorded` times out."""

    def __init__(self, ok: bool):
        checks = [{"name": "ball held at its target", "value": 1.2, "limit": 3.0, "ok": ok}]
        self.trials: list = []
        self._trial = {"type": "trial", "ok": ok, "checks": checks, "score": {"held_s": 1.2}}

    def let_go(self):
        pass

    def command(self, msg, until=None, timeout=5.0):
        self.trials.append(dict(self._trial))

    def wait_for(
        self, pred, timeout=20.0
    ):  # (the mode lets go of balance a tick after the verdict: run_trial waits for it, so `state.busy` is false)
        self.waited = pred({"host": {"mode": "balance"}}) is False and pred({"host": {"mode": "idle"}}) is True
        return True

    def wait_recorded(self, name, timeout=60.0):
        raise TimeoutError(f"no `recorded` for {name} within {timeout:g} s")


def test_a_recording_that_never_comes_does_not_take_the_trial_s_verdict_away():
    msg = {"type": "mode", "mode": "balance", "secs": 10, "record": "r1"}
    fake = _NoRecording(True)
    done = trials.run_trial(cast(Client, fake), msg, 5.0)
    assert fake.waited  # (the state printed after the verdict is the machine's, not the trial's last tick)
    assert (
        done["recorded"] is None and "no `recorded`" in done["recorded_why"] and done["trial"]["ok"]
    )  # (passed: the command is ok)
    with pytest.raises(Fail) as e:
        trials.run_trial(cast(Client, _NoRecording(False)), msg, 5.0)
    kept = cast(dict, e.value.result)
    assert (
        e.value.code == "failed" and "ball held at its target" in e.value.message
    )  # (failed: exit 1 with its checks, not exit 3)
    assert kept["recorded"] is None and kept["score"] == {"held_s": 1.2}


def test_a_run_whose_recording_never_comes_says_so_in_its_result():
    class Gone(Runner):
        def wait_recorded(self, name, timeout=60.0):
            raise TimeoutError("no `recorded` within 60 s")

    done = trials.run_script(cast(Client, Gone(None)), {"type": "script", "routine": "wobble", "record": "mine"}, 5.0)
    assert done["recorded"] is None and "no `recorded`" in done["recorded_why"] and done["done"] == "wobble"


@pytest.mark.parametrize(
    ("move", "kind", "said"),
    [("stopped", Fail, "Stop was pressed"), ("refused", Refused, "the move home first was refused: no walk")],
)
def test_a_way_home_that_is_stopped_or_refused_leaves_the_routine_unstarted(move, kind, said):
    sent: list = []

    class Away:
        def command(self, msg, until=None, timeout=5.0):
            sent.append(msg)
            raise Refused("not at home: Move home first: `move --target home`", re="script")

        def frame(self, fresh=False, timeout=5.0):
            return {"host": {"moved": {"outcome": "done", "stopped": True}}}

    def go_home() -> dict:
        if move == "refused":
            raise Refused("no walk", re="move")
        return {"outcome": "done", "T": 1.0}

    with pytest.raises(kind, match=said):
        trials.run_script(cast(Client, Away()), {"type": "script", "routine": "wobble"}, 5.0, go_home)
    assert len(sent) == 1
