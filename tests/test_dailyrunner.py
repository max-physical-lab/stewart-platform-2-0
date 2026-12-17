"""Line A of the daily report (tools/dailyrunner.py): the runner each hub actually runs, read from felix's process table."""

from tools import dailyrunner as rn

PS = """\
  100     1 /usr/sbin/launchd
  201     1 /Users/chenliangyu/.local/bin/uv run --frozen python -m host.server 8730 --camera emu
  202   201 /Users/chenliangyu/project/.venv/bin/python -m host.server 8730 --camera emu
  203   202 /Users/chenliangyu/.cache/sp2-rtcore/sp2-daemon-ab13f29dddc4 --hub 8730
  301     1 uv run python -m host.server 8731 --camera real
  302   301 python -m host.server 8731 --camera real
  400     1 python -m host.server 87300 --camera emu
"""


def test_a_hub_with_a_daemon_child_runs_rtcore_with_the_daemons_cache_key():
    assert rn.runner(rn.parse(PS), 8730) == {"runner": "rtcore", "key": "ab13f29dddc4", "pid": 203}


def test_a_hub_without_a_daemon_child_runs_python():
    assert rn.runner(rn.parse(PS), 8731) == {"runner": "python", "key": None, "pid": 301}


def test_a_port_is_matched_as_a_whole_token_and_a_missing_hub_is_not_running():
    assert rn.runner(rn.parse(PS), 8799) == {"runner": "not running", "key": None, "pid": None}
    assert rn.runner(rn.parse("400 1 python -m host.server 87300"), 8730)["runner"] == "not running"


def test_the_issue_state_comes_from_the_sweep_and_is_unknown_without_it():
    assert rn.issue_closed([{"number": 1285, "state": "CLOSED"}]) is True
    assert rn.issue_closed([{"number": 1285, "state": "OPEN"}]) is False
    assert rn.issue_closed([{"number": 1}]) is None
    assert rn.issue_closed("not measured: no sweep") is None


def test_until_1285_closes_a_python_hub_is_a_finding_and_afterwards_an_alarm():
    hubs = {
        "SIM": {"runner": "python", "key": None, "pid": 1},
        "REAL": {"runner": "rtcore", "key": "ab13f29dddc4", "pid": 2},
    }
    open_ = rn.findings({"hubs": hubs, "issue_1285_closed": False})
    assert open_ == [
        "!! FINDING: SIM runs the python runner, not rtcore (until #1285 lands: deploys fall back to Python when no daemon is cached)"
    ]
    closed = rn.findings({"hubs": hubs, "issue_1285_closed": True})
    assert closed == ["!! ALARM: SIM runs the python runner, not rtcore (#1285 is closed)"]
    assert rn.findings({"hubs": hubs, "issue_1285_closed": None})[0].endswith("so this is a finding)")


def test_an_rtcore_hub_or_a_measurement_that_did_not_happen_gives_no_finding():
    rtcore = {"hubs": {"SIM": {"runner": "rtcore", "key": "ab13f29dddc4", "pid": 1}}, "issue_1285_closed": False}
    assert rn.findings(rtcore) == []
    assert rn.findings("not measured: felix did not answer") == []


def test_the_line_names_each_hub_with_its_daemon_key():
    d = {
        "hubs": {
            "SIM": {"runner": "python", "key": None, "pid": 1},
            "REAL": {"runner": "rtcore", "key": "ab13f29dddc4", "pid": 2},
        },
        "issue_1285_closed": False,
    }
    assert rn.line(d) == ["A Runner per hub (felix ps): SIM python; REAL rtcore sp2-daemon-ab13f29dddc4"]
    assert rn.line("not measured: felix did not answer") == ["A Runner per hub: not measured: felix did not answer"]
