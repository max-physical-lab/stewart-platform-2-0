"""host.client's command line (host/client/cli.py): where it connects, what it claims, and that it never commands the real machine
unless the command line says so. A fake Client: no server."""

import json
from typing import cast

import pytest

from host.client import cli
from host.contract import verbs
from host.client.api import Client
from host.client.envelope import Fail
from space.scene import home_pose


from tests.client_box import Fake, ended_with, install, refused


@pytest.fixture
def fake(monkeypatch):
    return install(monkeypatch)


def test_client_never_defaults_to_real(fake, monkeypatch, capsys):
    monkeypatch.setenv("SP2_HUB", "real")  # not a default: only --hub says where
    cli.main(["power", "enable"])
    assert fake.made[-1].url == cli.hub_url("dev") == "http://127.0.0.1:8710"
    fake.machine = "real:/dev/ttyACM0"  # a dev port that turns out to be the real machine
    assert refused(capsys, ["power", "enable"]) and fake.made[-1].sent == [] and fake.made[-1].claims == 0
    assert "--hub real" in refused(capsys, ["--hub", "http://127.0.0.1:8731", "mode", "idle"])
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
    assert [f.sent for f in fake.made] == [
        [{"type": "power", "action": "stop"}],
        [{"type": "stopScript"}],
        [{"type": "mode", "mode": "idle"}],
    ]


def test_the_wait_of_the_idle_park_is_said_without_a_claim_unless_a_page_leads(fake, monkeypatch):
    """#1890: the claim stops the idle park's own move, which only runs while nobody leads. With a page there the claim is what waits its lease out."""
    cli.main(["park", "--after", "20"])
    frame = fake.frame
    monkeypatch.setattr(fake, "frame", lambda self, **kw: {**frame(self), "lease": {"holder": 6, "ttl": 0.0}})
    cli.main(["park", "--after", "20"])
    monkeypatch.setattr(fake, "frame", lambda self, **kw: {**frame(self), "lease": {"holder": 6, "ttl": 1.4}})
    cli.main(["park", "--after", "20"])
    assert [f.claims for f in fake.made] == [0, 0, 1]
    assert [f.sent for f in fake.made] == [[{"type": "park", "after": 20.0}]] * 3


def test_power_motor_prints_the_supply_state_the_hub_answers(fake, capsys):
    cli.main(["power", "motor", "ask"])
    assert json.loads(capsys.readouterr().out)["result"] == {"asked": "power"}
    assert fake.made[-1].sent == [{"type": "power", "action": "motor", "state": "ask"}] and fake.made[-1].claims == 1


def test_power_motor_on_waits_until_the_drives_can_be_used(fake, monkeypatch):
    """The G474 answers at once and the drives boot after it: the command's state is read once every leg reads, or a wait names a person's step."""
    said = []

    def wait_for(self, pred, timeout):
        frames = [("booting", None), ("legs_unread", None), ("off", {"next": []}), ("off", None)]
        said.extend(pred({"board": {"state": state}, "host": {"power": {"waiting": w}}}) for state, w in frames)
        said.append(pred({"board": {"state": "legs_unread"}, "host": {"power": {"waiting": {"next": ["x"]}}}}))
        return True

    monkeypatch.setattr(fake, "wait_for", wait_for, raising=False)
    cli.main(["--hub", "real", "power", "motor", "on"])
    assert said == [False, False, False, True, True]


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
    assert cli.joined(["move", "--target", "-12,12,5,0,-8,10", "--speed", "-1"]) == [
        "move",
        "--target=-12,12,5,0,-8,10",
        "--speed",
        "-1",
    ]
    ns = cli.parser().parse_args(cli.joined(["move", "--target", "-12,12,5,0,-8,10"]))
    assert ns.target == [-12.0, 12.0, 5.0, 0.0, -8.0, 10.0]


def test_the_rig_is_read_where_hello_carries_it():
    assert verbs.rig_of_hello({"machineInfo": {"rig": "platform"}}) == "platform"
    assert verbs.rig_of_hello({"rig": "platform"}) == "platform" and verbs.rig_of_hello({}) == "platform"


def test_a_move_without_a_speed_leaves_the_servers_default_to_the_server():
    """The client never applies a default speed of its own (host/served/realmove.py reads MOVE_SPEED): no `speed` key without --speed."""
    import threading
    from types import SimpleNamespace
    from typing import Any, cast

    sent: list[dict] = []
    planned: list[dict] = []
    c = SimpleNamespace(
        _cv=threading.Condition(),
        planned=planned,
        command=lambda msg, until=None, timeout=5.0: (sent.append(msg), planned.append({"T": 1.0})),
    )
    Client.move(cast(Any, c), [0.0] * 6)
    Client.move(cast(Any, c), [0.0] * 6, 0.3)
    assert "speed" not in sent[0] and sent[1]["speed"] == 0.3


def test_a_routine_run_needs_no_name_and_the_listings_wait_for_their_answer(fake, capsys):
    msg = cli.message(cli.parser().parse_args(["run", "--routine", "wobble"]))
    assert msg == {
        "type": "script",
        "routine": "wobble",
    }  # (the host takes `routine` alone: host/served/realcmd.py record)
    cli.main(["runs", "list"])
    cli.main(["routines", "list"])
    assert [f.sent for f in fake.made] == [
        [{"type": "runs", "action": "list"}],
        [{"type": "routines", "action": "list"}],
    ]
    assert capsys.readouterr().out.count("asked") == 2  # (printed: asked, not fired and forgotten)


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
    doc = ended_with(capsys, ["runs", "tape", "x", "--out", str(tmp_path)], 64)
    assert doc["error"]["code"] == "usage" and "a folder" in doc["error"]["message"] and not fake.made

    def unreadable(hub):
        raise FileNotFoundError(2, "No such file or directory", "/no/such.json")

    monkeypatch.setattr(cli.paths, "url", unreadable)
    assert "endpoint table" in ended_with(capsys, ["--hub", "real", "status"], 64)["error"]["message"]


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
    assert (
        doc["ok"] is True
        and doc["result"] == {"arc": [[0.0, 1.0, 2.0, 3.0]]}
        and fake.made[-1].sent[-1]["action"] == "preview"
    )
    cli.main(["sim", "place", "xy=1,2"])
    doc = json.loads(capsys.readouterr().out.splitlines()[-1])
    assert "result" not in doc and fake.made[-1].sent[-1]["action"] == "place"


def test_verbs_are_the_usage_lines_and_the_hello_leaves_them_out(fake, capsys, monkeypatch):
    """`verbs` is 33 KB as wire rows and `hello` 46 KB with them: an agent gets the usage lines, grouped by what they do, and asks `--help` for the rest."""
    rows = [
        {"type": "claim", "cli": "power enable", "summary": "x" * 300, "args": {}},
        {"type": "frame", "cli": None, "summary": "wire only"},
    ]
    monkeypatch.setattr(
        Fake,
        "hello",
        lambda self: {"machine": "emu", "build": "0123456789abcdef", "rig": "platform", "home": [0] * 6, "verbs": rows},
    )
    capsys.readouterr()
    cli.main(["verbs"])
    said = json.loads(capsys.readouterr().out)
    assert (
        said["recordings, routines, devices"] == "power enable"
        and said["state"]["power"]
        and "watch" in said["reads"]
        and "function" in said["note"]
    )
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

    moving, rest = (
        {"power_can": {"enable": "moving"}},
        {"power_can": {"enable": None}, "host": {"power": {"state": "on"}}},
    )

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
    monkeypatch.setattr(
        fake, "hello", lambda self: {"machine": "emu", "build": "0123456789abcdef", "rig": "platform", "home": home}
    )
    capsys.readouterr()
    cli.main(["watch", "0.01"])
    line = json.loads(capsys.readouterr().out.splitlines()[0])
    assert line["home"] == home


def test_run_with_a_bare_name_runs_that_saved_routine(fake):
    """A positional name becomes the saved routine in the wire message."""
    c = Fake("u")
    sent = cli.routine_named(cli.Ctx(cast(Client, c), {"type": "script", "name": "sweep-default"}, 5.0))
    assert sent == {"type": "script", "name": "routine", "routine": "sweep-default"}
    for msg in ({"type": "script", "routine": "wobble"}, {"type": "script", "name": "routine"}, {"type": "script"}):
        assert cli.routine_named(cli.Ctx(cast(Client, c), msg, 5.0)) == msg


@pytest.mark.parametrize("ok", [True, False])
def test_cal_recalibrate_answers_with_its_own_end_never_the_last_job_s(monkeypatch, ok):
    """The reply comes before the first frame that shows the job: the frame at hand still says how the last one ended."""

    def shown(running, result):
        return {"host": {"recalibrate": {"running": running, "step": None, "result": result}}}

    last = {"ok": True, "code": "done", "at": 100.0, "why": "calibrated, holding at home"}
    mine = {"ok": ok, "code": "done" if ok else "no_view", "at": 200.0, "why": "this one"}
    frames = [shown(False, last), shown(False, last), shown(True, None), shown(False, mine)]

    class Hub:
        def frame(self):
            return frames[0]

        def wait_until(self, pred, timeout, what=""):
            while not pred():
                if len(frames) == 1:
                    return False
                frames.pop(0)
            return True

    monkeypatch.setattr(cli, "ask", lambda *a: {"ok": True})
    x = cli.Ctx(cast(Client, Hub()), {"type": "calrun", "action": "recalibrate"}, 5.0)
    if ok:
        assert cli.HANDLERS["calrun"](x) == mine
    else:
        with pytest.raises(Fail, match="no_view"):
            cli.HANDLERS["calrun"](x)


class _Playing:
    """A client of a hub whose script shows these progresses of its script (None: it has ended), a frame each 0.125 s."""

    def __init__(self, elapsed: list[float | None]):
        self.sent: list[dict] = []
        self.said = [
            {"t": 0.125 * i, "host": {"script": None if e is None else {"elapsed": e}}} for i, e in enumerate(elapsed)
        ]
        self.read = 0

    def command(self, msg, until=None, timeout=5.0):
        self.sent.append(msg)

    def frame(self, fresh=False, timeout=5.0):
        return self.said[min(self.read, len(self.said) - 1)]

    def wait_for(self, pred, timeout=20.0):
        while self.read < len(self.said):
            if pred(self.said[self.read]):
                return True
            self.read += 1
        return False


def _clocked(action: str, elapsed: list[float | None]) -> int:
    """`script ACTION` as the CLI dispatches it, on a hub that shows these progresses -> how many frames it read past."""
    c = _Playing(elapsed)
    msg = {"type": "script", "action": action}
    assert cli.HANDLERS["script"](cli.Ctx(cast(Client, c), msg, 5.0)) is None and c.sent == [msg]
    return c.read


def test_a_script_pause_returns_once_the_script_stands_and_a_resume_once_it_moves():
    """#1946: both waited for the run's end, which a paused script never reaches."""
    assert _clocked("pause", [1.0, 1.1, 1.15, 1.16, 1.16, 1.16, 1.16, 1.16]) == 5
    assert _clocked("resume", [1.16, 1.16, 1.17, 1.2, 1.3]) == 2
    assert _clocked("resume", [1.16, None]) == 1  # (its last stretch was shorter than the wait for a refusal)


def test_a_script_pause_or_resume_that_does_not_take_is_an_error():
    with pytest.raises(TimeoutError, match="did not pause"):
        _clocked("pause", [1.0, 1.1, 1.2, 1.3, 1.4])
    with pytest.raises(TimeoutError, match="did not resume"):
        _clocked("resume", [1.16] * 5)
    with pytest.raises(Fail, match="ended before the pause"):
        _clocked("pause", [5.8, 5.9, None])
