"""host.client's command line (host/client/cli.py): where it connects, what it claims, and that it never commands the real machine
unless the command line says so. A fake Client: no server."""

import json
from typing import cast

import pytest

from host.client import cli, trials
from host.contract import verbs
from host.client.api import Client
from host.client.envelope import Fail
from space.scene import home_pose


class Fake:
    """host.client.api.Client's surface the CLI uses; records what is sent."""

    made: list = []
    machine = "emu"
    rig = "platform"

    def __init__(self, url, timeout=30.0, who=None):
        self.url, self.who, self.sent, self.claims, self.you = url, who, [], 0, 3
        Fake.made.append(self)

    def __enter__(self):
        return self

    def __exit__(self, *exc):
        pass

    def hello(self):
        return {"machine": Fake.machine, "build": "0123456789abcdef", "rig": Fake.rig}

    def claim(self, timeout=5.0):
        self.claims += 1

    def power(self, action, timeout=5.0, **fields):
        self.sent.append({"type": "power", "action": action, **fields})

    def stop_script(self):
        self.sent.append({"type": "stopScript"})

    def frame(self, fresh=False, timeout=5.0):
        return {
            "t": 1.0,
            "driver": self.you,
            "lease": {},
            "host": {"mode": "idle", "pose": [0.0] * 6, "power": {"state": "off", "drives": ["off"] * 6, "fault": None, "next": ["power enable"]}},
        }

    def command(self, msg, until=None, timeout=5.0):
        self.sent.append(msg)

    def preview(self, msg, timeout=5.0):
        self.sent.append(msg)
        return {"arc": [[0.0, 1.0, 2.0, 3.0]]}

    def ask(self, msg, timeout=10.0):
        self.sent.append(msg)
        return {"asked": msg["type"]}


@pytest.fixture
def fake(monkeypatch):
    Fake.made, Fake.machine = [], "emu"
    monkeypatch.setattr(cli, "Client", Fake)
    return Fake


def _refused(capsys, argv: list[str]) -> str:
    """The command's end as a program reads it: exit code 2 (refused) and one failed document on stdout; -> its message."""
    capsys.readouterr()
    with pytest.raises(SystemExit) as e:
        cli.main(argv)
    assert e.value.code == 2
    doc = json.loads(capsys.readouterr().out.splitlines()[-1])
    assert doc["ok"] is False and doc["error"]["code"] == "refused"
    return doc["error"]["message"]


def test_client_never_defaults_to_real(fake, monkeypatch, capsys):
    monkeypatch.setenv("SP2_HUB", "real")  # not a default: only --hub says where
    cli.main(["power", "enable"])
    assert fake.made[-1].url == cli.hub_url("dev") == "http://127.0.0.1:8710"
    fake.machine = "real:/dev/ttyACM0"  # a dev port that turns out to be the real machine
    assert _refused(capsys, ["power", "enable"]) and fake.made[-1].sent == [] and fake.made[-1].claims == 0
    assert "--hub real" in _refused(capsys, ["--hub", "http://127.0.0.1:8731", "mode", "idle"])
    cli.main(["--hub", "real", "power", "stop"])  # Stop: free, every page's
    cli.main(["power", "stop"])  # free verbs need no literal --hub real either
    cli.main(["--hub", "real", "power", "enable"])
    assert fake.made[-1].sent == [{"type": "power", "action": "enable"}] and fake.made[-1].claims == 1
    assert "[REAL /dev/ttyACM0 rig=platform sha=0123456789ab]" in capsys.readouterr().err


def test_stop_and_stop_script_never_claim(fake):
    cli.main(["power", "stop"])
    cli.main(["stop-script"])
    cli.main(["mode", "idle"])
    assert [f.claims for f in fake.made] == [0, 0, 1]
    assert [f.sent for f in fake.made] == [[{"type": "power", "action": "stop"}], [{"type": "stopScript"}], [{"type": "mode", "mode": "idle"}]]


def test_power_motor_prints_the_supply_state_the_hub_answers(fake, capsys):
    cli.main(["power", "motor", "ask"])
    assert json.loads(capsys.readouterr().out)["result"] == {"asked": "power"}
    assert fake.made[-1].sent == [{"type": "power", "action": "motor", "state": "ask"}] and fake.made[-1].claims == 1


def test_hubs_and_usage_errors(fake):
    assert cli.hub_url("emu:8799") == "http://127.0.0.1:8799" and cli.hub_url("http://h:1") == "http://h:1"
    assert cli.hub_url("sim").endswith(":8730") and cli.hub_url("real").endswith(":8731")
    with pytest.raises(ValueError, match="--hub"):
        cli.hub_url("felix")
    with pytest.raises(SystemExit):  # a k=v pair without `=`: argparse's usage error, not a crash
        cli.main(["run", "excite", "scale"])
    with pytest.raises(SystemExit):  # gui_only: no --force flag
        cli.main(["power", "release", "--force"])
    assert not fake.made


def test_a_value_starting_with_a_minus_reaches_its_option():
    assert cli.joined(["move", "--target", "-12,12,5,0,-8,10", "--speed", "-1"]) == ["move", "--target=-12,12,5,0,-8,10", "--speed", "-1"]
    ns = cli.parser().parse_args(cli.joined(["move", "--target", "-12,12,5,0,-8,10"]))
    assert ns.target == [-12.0, 12.0, 5.0, 0.0, -8.0, 10.0]


def test_the_rig_is_read_where_hello_carries_it():
    assert verbs.rig_of_hello({"machineInfo": {"rig": "crank-level"}}) == "crank-level"
    assert verbs.rig_of_hello({"rig": "platform"}) == "platform" and verbs.rig_of_hello({}) == "platform"


def test_a_move_without_a_speed_leaves_the_servers_default_to_the_server():
    """The client never applies a default speed of its own (host/served/realmove.py reads MOVE_SPEED): no `speed` key without --speed."""
    import threading
    from types import SimpleNamespace
    from typing import Any, cast

    sent: list[dict] = []
    planned: list[dict] = []
    c = SimpleNamespace(_cv=threading.Condition(), planned=planned, command=lambda msg, until=None, timeout=5.0: (sent.append(msg), planned.append({"T": 1.0})))
    Client.move(cast(Any, c), [0.0] * 6)
    Client.move(cast(Any, c), [0.0] * 6, 0.3)
    assert "speed" not in sent[0] and sent[1]["speed"] == 0.3


def test_a_routine_run_needs_no_name_and_the_listings_wait_for_their_answer(fake, capsys):
    msg = cli.message(cli.parser().parse_args(["run", "--routine", "wobble"]))
    assert msg == {"type": "script", "routine": "wobble"}  # (the host takes `routine` alone: host/served/realcmd.py record)
    cli.main(["runs", "list"])
    cli.main(["routines", "list"])
    assert [f.sent for f in fake.made] == [[{"type": "runs", "action": "list"}], [{"type": "routines", "action": "list"}]]
    assert capsys.readouterr().out.count("asked") == 2  # (printed: asked, not fired and forgotten)


class Runner:
    """A client of a hub that runs a routine for two frames and writes its recording after the script has ended (the file's export is later than the run)."""

    def __init__(self, recording):
        host = {"recording": recording, "power": {"state": "on", "fault": ""}}
        at = [{"host": {**host, "script": script}} for script in ({"elapsed": 0.0}, {"elapsed": 1.0}, None)]
        self.cur, self.frames = at[0], iter(at[1:])
        self.waited = []
        self.let = None  # what had been waited for when the lease was let go

    def command(self, msg, until=None, timeout=5.0):
        pass

    def let_go(self):
        self.let = list(self.waited)

    def frame(self, fresh=False, timeout=5.0):
        self.cur = next(self.frames, self.cur)
        return self.cur

    def wait_for(self, pred, timeout=20.0):
        return pred(self.cur)

    def wait_recorded(self, name, timeout=60.0):
        self.waited.append(name)
        return {"name": name, "samples": 7}


def test_a_routine_run_waits_for_its_recording_and_prints_the_name_the_host_gave_it(capsys):
    c = Runner({"name": "wobble-1207120000", "kind": "script", "t": 1.0})
    done = trials.run_script(cast(Client, c), {"type": "script", "routine": "wobble"}, 5.0)  # (no --record: the host stamped the name)
    assert c.waited == ["wobble-1207120000"] and done["recorded"]["name"] == "wobble-1207120000"
    assert c.let == []  # (#840: the script is over, so the lease is let go before the wait for its recording)
    said = capsys.readouterr()
    assert said.out == "" and json.loads(said.err.splitlines()[0])["elapsed"] == 1.0  # (progress is stderr's: stdout is the document's, #791)
    c = Runner({"name": "morning", "kind": "session", "t": 9.0})  # a session recording holds the run: no bundle of its own to wait for
    done = trials.run_script(cast(Client, c), {"type": "script", "routine": "wobble"}, 5.0)
    assert c.waited == [] and done["session_recording"] == "morning" and "recorded" not in done
    c = Runner(None)
    trials.run_script(cast(Client, c), {"type": "script", "routine": "wobble", "record": "mine"}, 5.0)  # `--record ID`: that name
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
    score = {"held_s": 1.2, "track_mm": {"max": 90.0, "rms": 40.0}}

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
    assert "--disturb" in _refused(capsys, ["mode", "idle", "--disturb", "8"])
    assert fake.made[-1].claims == 0 and fake.made[-1].sent == []  # (#641: a refusal that needs no hub came before the claim)


def _ended_with(capsys, argv: list[str], code: int) -> dict:
    """A command's end: the exit code and, last on stdout, the one document (#640)."""
    capsys.readouterr()
    with pytest.raises(SystemExit) as e:
        cli.main(argv)
    assert e.value.code == code
    return json.loads(capsys.readouterr().out.splitlines()[-1])


def test_a_pair_cannot_replace_the_verbs_own_fields(fake, capsys):
    doc = _ended_with(capsys, ["sim", "place", "type=power"], 64)  # (#641: the gate and the dispatch read what the row says)
    assert doc["error"]["code"] == "usage" and "type" in doc["error"]["message"] and not fake.made
    assert "action" in _ended_with(capsys, ["sim", "place", "action=reset", "a=1"], 64)["error"]["message"]
    cli.main(["sim", "place", "height=50"])  # (a parameter of the action: taken as before)
    assert fake.made[-1].sent[-1]["height"] == 50.0 and fake.made[-1].sent[-1]["type"] == "sim"


def test_ctrl_c_a_surprise_and_a_lost_hello_each_end_with_the_one_document(fake, capsys, monkeypatch):
    def boom(exc):
        def command(self, msg, until=None, timeout=5.0):
            raise exc

        return command

    monkeypatch.setattr(fake, "command", boom(KeyboardInterrupt()))
    doc = _ended_with(capsys, ["mode", "idle"], 130)
    assert doc["ok"] is False and doc["error"]["code"] == "interrupted" and "lease is let go" in doc["error"]["message"] and "state" in doc
    monkeypatch.setattr(fake, "command", boom(KeyError("pose")))
    doc = _ended_with(capsys, ["mode", "idle"], 70)
    assert doc["error"]["code"] == "internal" and "KeyError" in doc["error"]["message"]
    bare = object.__new__(Client)  # a client that was never told hello
    bare.hello_msg = None
    with pytest.raises(ConnectionError, match="no hello"):
        bare.hello()


def test_an_out_file_that_cannot_be_written_is_a_usage_error_before_the_hub_is_asked(fake, capsys, tmp_path):
    doc = _ended_with(capsys, ["runs", "tape", "x", "--out", str(tmp_path / "no" / "such" / "x.gz")], 64)
    assert doc["error"]["code"] == "usage" and "does not exist" in doc["error"]["message"] and "no/such" in doc["error"]["message"]
    locked = tmp_path / "ro"
    locked.mkdir()
    locked.chmod(0o500)
    try:
        assert "not writable" in _ended_with(capsys, ["runs", "tape", "x", "--out", str(locked / "x.gz")], 64)["error"]["message"]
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

    def wait_for(self, pred, timeout=20.0):  # (the mode lets go of balance a tick after the verdict: run_trial waits for it, so `state.busy` is false)
        self.waited = pred({"host": {"mode": "balance"}}) is False and pred({"host": {"mode": "idle"}}) is True
        return True

    def wait_recorded(self, name, timeout=60.0):
        raise TimeoutError(f"no `recorded` for {name} within {timeout:g} s")


def test_a_recording_that_never_comes_does_not_take_the_trial_s_verdict_away():
    msg = {"type": "mode", "mode": "balance", "secs": 10, "record": "r1"}
    fake = _NoRecording(True)
    done = trials.run_trial(cast(Client, fake), msg, 5.0)
    assert fake.waited  # (the state printed after the verdict is the machine's, not the trial's last tick)
    assert done["recorded"] is None and "no `recorded`" in done["recorded_why"] and done["trial"]["ok"]  # (passed: the command is ok)
    with pytest.raises(Fail) as e:
        trials.run_trial(cast(Client, _NoRecording(False)), msg, 5.0)
    kept = cast(dict, e.value.result)
    assert e.value.code == "failed" and "ball held at its target" in e.value.message  # (failed: exit 1 with its checks, not exit 3)
    assert kept["recorded"] is None and kept["score"] == {"held_s": 1.2}


def test_a_run_whose_recording_never_comes_says_so_in_its_result():
    class Gone(Runner):
        def wait_recorded(self, name, timeout=60.0):
            raise TimeoutError("no `recorded` within 60 s")

    done = trials.run_script(cast(Client, Gone(None)), {"type": "script", "routine": "wobble", "record": "mine"}, 5.0)
    assert done["recorded"] is None and "no `recorded`" in done["recorded_why"] and done["done"] == "wobble"


def test_a_ctrl_c_after_the_success_is_not_a_second_document(fake, capsys, monkeypatch):
    """#670: the document is out before the connection closes; an interrupt while it closes must not print `interrupted` after an `ok`."""

    def leave(self, *exc):
        raise KeyboardInterrupt

    monkeypatch.setattr(fake, "__exit__", leave)
    capsys.readouterr()
    cli.main(["mode", "idle"])  # (no exit: the command had succeeded)
    docs = [json.loads(line) for line in capsys.readouterr().out.splitlines() if line.startswith("{")]
    assert len(docs) == 1 and docs[0]["ok"] is True


def test_an_out_that_is_a_folder_and_an_unreadable_endpoint_table_are_usage_errors(fake, capsys, tmp_path, monkeypatch):
    doc = _ended_with(capsys, ["runs", "tape", "x", "--out", str(tmp_path)], 64)
    assert doc["error"]["code"] == "usage" and "a folder" in doc["error"]["message"] and not fake.made

    def unreadable(hub):
        raise FileNotFoundError(2, "No such file or directory", "/no/such.json")

    monkeypatch.setattr(cli.paths, "url", unreadable)
    assert "endpoint table" in _ended_with(capsys, ["--hub", "real", "status"], 64)["error"]["message"]


def test_a_negative_number_with_an_exponent_reaches_its_option():
    assert cli.joined(["mode", "balance", "--at", "-1e3,2"]) == ["mode", "balance", "--at=-1e3,2"]
    assert cli.joined(["mode", "balance", "--at", "-1.5E-2,-2"]) == ["mode", "balance", "--at=-1.5E-2,-2"]


def test_a_route_prints_the_same_envelope_as_a_verb(capsys, monkeypatch):
    import io
    import urllib.request

    class Resp(io.BytesIO):
        def __enter__(self):
            return self

        def __exit__(self, *exc):
            pass

    monkeypatch.setattr(urllib.request, "urlopen", lambda req, timeout=None: Resp(b'{"runs": []}'))
    capsys.readouterr()
    cli.main(["--hub", "emu:1", "robot"])
    doc = json.loads(capsys.readouterr().out.splitlines()[-1])
    assert doc == {"ok": True, "verb": "robot", "result": {"runs": []}}


def test_a_sim_preview_returns_the_predicted_flight_and_other_sim_verbs_the_state(fake, capsys):
    capsys.readouterr()
    cli.main(["sim", "preview", "aim=1,2"])
    doc = json.loads(capsys.readouterr().out.splitlines()[-1])
    assert doc["ok"] is True and doc["result"] == {"arc": [[0.0, 1.0, 2.0, 3.0]]} and fake.made[-1].sent[-1]["action"] == "preview"
    cli.main(["sim", "place", "xy=1,2"])
    doc = json.loads(capsys.readouterr().out.splitlines()[-1])
    assert "result" not in doc and fake.made[-1].sent[-1]["action"] == "place"


def test_verbs_are_the_usage_lines_and_the_hello_leaves_them_out(fake, capsys, monkeypatch):
    """`verbs` is 33 KB as wire rows and `hello` 46 KB with them: an agent gets the usage lines, grouped by what they do, and asks `--help` for the rest."""
    rows = [{"type": "claim", "cli": "power enable", "summary": "x" * 300, "args": {}}, {"type": "frame", "cli": None, "summary": "wire only"}]
    monkeypatch.setattr(Fake, "hello", lambda self: {"machine": "emu", "build": "0123456789abcdef", "rig": "platform", "home": [0] * 6, "verbs": rows})
    capsys.readouterr()
    cli.main(["verbs"])
    said = json.loads(capsys.readouterr().out)
    assert said["recordings, routines, devices"] == "power enable" and said["state"]["power"] and "watch" in said["reads"] and "function" in said["note"]
    cli.main(["verbs", "--full"])
    assert json.loads(capsys.readouterr().out) == rows
    cli.main(["hello"])
    said = json.loads(capsys.readouterr().out)
    assert "verbs" not in said and said["home"] == [0] * 6


def test_an_empty_routine_list_says_how_to_make_one(fake, capsys):
    capsys.readouterr()
    cli.main(["routines", "list"])
    doc = json.loads(capsys.readouterr().out.splitlines()[-1])
    assert "routines compile" in doc["result"]["note"] and "run --routine" in doc["result"]["note"]


def test_enable_waits_for_a_platform_still_settling():
    """#714: right after a stop the frames refuse Enable as `moving` and `next` says `once at rest`: the command waits for the rest, then goes."""
    from host.client.api import Client

    moving, rest = {"power_can": {"enable": "moving"}}, {"power_can": {"enable": None}, "host": {"power": {"state": "on"}}}

    class Waiting:
        def __init__(self):
            self._frame, self.sent = moving, []

        def command(self, msg, until=None, timeout=5.0):
            assert self._frame is rest  # (nothing was sent while it moved)
            self.sent.append(msg)

        def wait_for(self, pred, timeout=20.0):
            assert not pred(self._frame)
            self._frame = rest
            return pred(rest)

    w = Waiting()
    Client.power(cast(Client, w), "enable")
    assert w.sent == [{"type": "power", "action": "enable"}]


def test_watch_prints_digests_that_name_the_home_the_hub_told(fake, capsys, monkeypatch):
    """cli watch: each line is the digest read against the hub's own home (97e576c72), as `status` and a command's state say."""
    monkeypatch.setattr(cli.time, "sleep", lambda s: None)
    home = home_pose().tolist()  # the hub's hello home is the built home pose (space/scene.py), not a copy of it
    monkeypatch.setattr(fake, "hello", lambda self: {"machine": "emu", "build": "0123456789abcdef", "rig": "platform", "home": home})
    capsys.readouterr()
    cli.main(["watch", "0.01"])
    line = json.loads(capsys.readouterr().out.splitlines()[0])
    assert line["home"] == home


def test_run_with_a_bare_name_runs_that_saved_routine_on_the_platform_only(fake):
    """The round-3 agent typed `run sweep-default` (the help shows `run [NAME]`) and was refused; the crank-level rig's NAME stays its own script."""
    c = Fake("u")
    sent = cli.routine_named(cli.Ctx(cast(Client, c), {"type": "script", "name": "sweep-default"}, 5.0))
    assert sent == {"type": "script", "name": "routine", "routine": "sweep-default"}
    for msg in ({"type": "script", "routine": "wobble"}, {"type": "script", "name": "routine"}, {"type": "script"}):
        assert cli.routine_named(cli.Ctx(cast(Client, c), msg, 5.0)) == msg
    Fake.rig = "crank-level"
    try:
        msg = {"type": "script", "name": "arrive"}
        assert cli.routine_named(cli.Ctx(cast(Client, c), msg, 5.0)) == msg
    finally:
        Fake.rig = "platform"
