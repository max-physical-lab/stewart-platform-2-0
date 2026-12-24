"""host.client's runs and trials (host/client/cli.py, host/client/trials.py): a routine run, a trial's verdict, and how a command ends
(one document, one exit code). A fake Client: no server."""

import json
import os
from typing import cast

import pytest

from host.client import cli, trials
from host.client.api import Client
from host.client.envelope import Fail
from tests.client_box import Runner, ended_with, install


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


def test_a_ball_tests_verdict_is_the_commands_and_says_why_it_did_not_pass():
    """`mode balance --test` waits for the verdict (it names no secs), and its failure is the test's own line, not a list of checks."""
    said = "G4 seed 1: at the rail at 7.5 s, 131 mm out"

    class Trial:
        def __init__(self, ok):
            self.trials, self.ok, self.waited = [], ok, 0.0

        def let_go(self):
            pass

        def command(self, msg, until=None, timeout=5.0):
            self.waited = timeout
            self.trials.append({"type": "trial", "ok": self.ok, "checks": [], "test": {"said": said, "void": None}})

        def wait_for(self, pred, timeout=20.0):
            return True

    msg = {"type": "mode", "mode": "balance", "test": "G4", "seed": 1}
    assert trials.timed_trial(msg)
    done, fake = trials.run_trial(cast(Client, c := Trial(True)), msg, 5.0), c
    assert done["trial"]["test"]["said"] == said and fake.waited >= 180 + 24
    with pytest.raises(Fail) as e:
        trials.run_trial(cast(Client, Trial(False)), msg, 5.0)
    assert said in e.value.message and cast(dict, e.value.result)["trial"]["ok"] is False


def test_at_is_a_field_of_the_mode_request():
    msg = cli.message(cli.parser().parse_args(["mode", "balance", "--secs", "12", "--at", "20,-10"]))
    assert msg["at"] == [20.0, -10.0] and msg["secs"] == 12.0
    assert "at" not in cli.message(cli.parser().parse_args(["mode", "balance", "--secs", "12"]))
    with pytest.raises(SystemExit):  # (one number: usage)
        cli.parser().parse_args(["mode", "balance", "--at", "20"])


def test_a_ball_test_is_sent_by_name_and_seed_without_the_plain_trials_seconds(capsys):
    msg = cli.message(cli.parser().parse_args(["mode", "balance", "--test", "G4", "--seed", "3"]))
    assert msg == {"type": "mode", "mode": "balance", "test": "G4", "seed": 3}
    with pytest.raises(SystemExit):
        cli.parser().parse_args(["mode", "balance", "--test", "G9"])
    assert "G9" in capsys.readouterr().out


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


def test_an_out_file_that_cannot_be_written_is_a_usage_error_before_the_hub_is_asked(
    fake, capsys, tmp_path, monkeypatch
):
    doc = ended_with(capsys, ["runs", "tape", "x", "--out", str(tmp_path / "no" / "such" / "x.gz")], 64)
    assert (
        doc["error"]["code"] == "usage"
        and "does not exist" in doc["error"]["message"]
        and "no/such" in doc["error"]["message"]
    )
    locked = tmp_path / "ro"
    locked.mkdir()
    # (the system's answer, not a mode bit: root, as in a container, may write to a 0o500 folder)
    monkeypatch.setattr(os, "access", lambda path, how: (path, how) != (str(locked), os.W_OK))
    assert (
        "not writable"
        in ended_with(capsys, ["runs", "tape", "x", "--out", str(locked / "x.gz")], 64)["error"]["message"]
    )


def test_the_verdict_of_a_trial_this_one_replaced_is_not_taken_for_its_own():
    """The hub says every trial's end to every client: the one that made way says its own while this one is starting."""
    heard: list[bool] = []

    class Two:
        trials: list = [{"type": "trial", "id": None, "run": "old", "ok": True, "checks": []}]

        def let_go(self):
            assert heard == [False, True]  # (the lease is this trial's until its own verdict)

        def command(self, msg, until=None, timeout=5.0):
            assert until is not None
            one = {"type": "trial", "id": "another client's", "run": "one", "ended": "a balance trial took its place"}
            for said in ({**one, "ok": False, "checks": []}, {**one, "id": msg["id"], "run": "two", "ended": "done"}):
                self.trials.append({"ok": True, "checks": [], **said})
                heard.append(until())

        def wait_for(self, pred, timeout=20.0):
            return True

    done = trials.run_trial(cast(Client, Two()), {"type": "mode", "mode": "balance", "secs": 10}, 5.0)
    assert (done["trial"]["run"], done["trial"]["ended"]) == ("two", "done")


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


def test_a_run_off_its_path_is_a_failure_that_says_so():
    class Off(Runner):
        def wait_recorded(self, name, timeout=60.0):
            return {"name": name, "ended": "off its path by 8.7 mm, first 11.2 s in", "tracking": {"secs": 20.0}}

    with pytest.raises(Fail, match="off its path by 8.7 mm, first 11.2 s in, not done") as e:
        trials.run_script(cast(Client, Off(None)), {"type": "script", "routine": "cool", "record": "mine"}, 5.0)
    assert cast(dict, e.value.result)["score"] == {"secs": 20.0}
