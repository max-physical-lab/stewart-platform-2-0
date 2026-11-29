"""The P1.10 staged runner (tools/p110_runner.py, tools/p110_gates.py; 10 §3.2/§4), pure: the transports are fakes (scripted frames, hello,
cal answers), time is injected. It pins: a human act is never assumed (exit 3, no hub call), a failed check stops with its rollback (exit 1),
the H2 jump window, the H1b gap budget, the H4 tracking bound, H-P0-2's rev and non-host keys, SKIP is not PASS, and a re-run resumes."""

from __future__ import annotations

import importlib
import io
import json
import math
import sys
from pathlib import Path

import pytest

TOOLS = Path(__file__).resolve().parent.parent / "tools"
sys.path.insert(0, str(TOOLS))
G = importlib.import_module("p110_gates")  # tools/ is not a package: loaded by path
R = importlib.import_module("p110_runner")


def frame(state="off", fault="", bad=0, q=None, qt=None, gap=0.1):
    q = [0.0] * 6 if q is None else q
    return {"host": {"power": {"state": state, "fault": fault, "drives": [], "clearable": False}, "q": q,
                     "qTarget": q if qt is None else qt, "link": {"bad": bad, "max_gap": gap}}}


class Hub:
    """Scripted host.client answers, keyed by the first verb word; `frames` is a list consumed in order (the last one repeats)."""

    def __init__(self, frames=None, hello=None, cal=None, diff=None):
        self.frames = list(frames or [frame()])
        self.hello_doc = hello or {"kind": "emu", "rig": "crank-level", "machineInfo": {"calibration": {"legacy": True}}}
        self.cal = cal or {"rev": 5, "turns": [0] * 6}
        self.diff_doc = diff or {}
        self.calls: list[list[str]] = []
        self.zero_calls: list[list[str]] = []

    def __call__(self, args: list[str]) -> dict:
        self.calls.append(args)
        if args == ["frame"]:
            return self.frames.pop(0) if len(self.frames) > 1 else self.frames[0]
        if args == ["hello"]:
            return self.hello_doc
        if args[:2] == ["cal", "status"]:
            return self.cal
        if args[:2] == ["cal", "diff"]:
            return self.diff_doc
        if args[:2] == ["legs", "move"]:
            return {"moved": args[2:4]}
        if args[:2] == ["cal", "zero"]:
            self.zero_calls.append(args)
            self.cal = {**self.cal, "rev": self.cal["rev"] + 2}  # the write: rev +2
            return {"written": True}
        raise AssertionError(f"unexpected hub call {args}")


def env(hub: Hub, machine="emu", exec_felix=None, t=None):
    clock = {"t": 0.0}

    def now():
        clock["t"] += 0.5
        return clock["t"] if t is None else t

    return R.Env(machine, "emu:9999" if machine == "emu" else "real", "~/deploy/real",
                 exec_felix or (lambda cmd: (0, "")), hub, sleep=lambda s: None, now=now)


def go(e, state_path: Path, cont=None, stop_at=None):
    out = io.StringIO()
    rc = R.run(e, R.load_state(state_path), state_path, cont, out)
    return rc, out.getvalue()


def test_a_human_act_is_never_assumed_and_makes_no_hub_call(tmp_path):
    hub = Hub()
    rc, text = go(env(hub), tmp_path / "s.json")
    assert rc == 3 and "WAITING: when done" in text and "--continue H1" in text
    assert hub.calls == []  # the first human gate reads nothing until it is told the act is done


def test_on_emu_the_felix_checks_are_skipped_and_the_stage_is_skip_not_pass(tmp_path):
    rc, text = go(env(Hub()), tmp_path / "s.json")
    assert "[SKIP] old daemon alive" in text and "H0: SKIP (nothing measured on this machine)" in text
    st = json.loads((tmp_path / "s.json").read_text())
    assert st["H0"] == "SKIP" and "H1" not in st  # H0 has nothing measured here: never recorded as PASS


def test_felix_checks_read_felix_and_fail_with_their_values(tmp_path):
    cmds = []

    def felix(cmd):
        cmds.append(cmd)
        return (0, "11 sec pid 18708 running" if "ps -p" in cmd else "")

    rc, text = go(env(Hub(), machine="felix", exec_felix=felix), tmp_path / "s.json")
    assert rc == 3 and any("[i]dent.bringup" in c for c in cmds)
    assert "[PASS] old daemon alive" in text and "[PASS] no calibration writer running" in text


def test_a_failed_check_stops_the_run_and_prints_the_rollback(tmp_path):
    frames = [frame(state="off", bad=1)]
    hub = Hub(frames=frames)
    sp = tmp_path / "s.json"
    rc, _ = go(env(hub), sp, cont="H1")  # H1 needs its act first: continue it, then H1a is human (waits)
    assert rc == 3
    sp.write_text(json.dumps({"H0": "SKIP", "H1": "PASS"}))
    rc, text = go(env(hub), sp, cont="H1a")
    assert rc == 1 and "link.bad == 0" in text and "FAIL" in text and "ROLLBACK H1a: close the drive 24 V" in text
    assert json.loads(sp.read_text())["H1a"] == "FAIL"


def test_h1a_passes_on_six_finite_readings_link_clean_and_off(tmp_path):
    hub = Hub(frames=[frame(state="off", bad=0, q=[0.1, 0.2, 0.3, 0.4, 0.5, 0.6])])
    sp = tmp_path / "s.json"
    sp.write_text(json.dumps({"H0": "SKIP", "H1": "PASS"}))
    rc, text = go(env(hub), sp, cont="H1a")
    assert "H1a: PASS" in text and rc == 3  # H1a passed; H1b is human and waits


def test_h1a_refuses_a_fault_as_off(tmp_path):
    hub = Hub(frames=[frame(state="off", fault="jump")])
    sp = tmp_path / "s.json"
    sp.write_text(json.dumps({"H0": "SKIP", "H1": "PASS"}))
    rc, text = go(env(hub), sp, cont="H1a")
    assert rc == 1 and "fault=jump" in text


def test_h1b_passes_when_the_largest_gap_is_within_the_handover_budget(tmp_path):
    hub = Hub(frames=[frame(gap=0.185), frame(gap=0.219)])
    sp = tmp_path / "s.json"
    sp.write_text(json.dumps({"H0": "SKIP", "H1": "PASS", "H1a": "PASS"}))
    rc, text = go(env(hub), sp, cont="H1b")
    assert "largest status gap ≤ 0.5 s" in text and "H1b: PASS" in text and "max_gap=0.219" in text


def test_h1b_fails_on_a_gap_past_half_a_second(tmp_path):
    hub = Hub(frames=[frame(gap=0.1), frame(gap=0.7)])
    sp = tmp_path / "s.json"
    sp.write_text(json.dumps({"H0": "SKIP", "H1": "PASS", "H1a": "PASS"}))
    rc, text = go(env(hub), sp, cont="H1b")
    assert rc == 1 and "max_gap=0.7" in text


def test_h2_enable_must_reach_on_within_six_seconds_without_a_jump(tmp_path):
    hub = Hub(frames=[frame(state="off"), frame(state="on")])
    sp = tmp_path / "s.json"
    sp.write_text(json.dumps({"H0": "SKIP", "H1": "PASS", "H1a": "PASS", "H1b": "PASS"}))
    rc, text = go(env(hub), sp, cont="H2")
    assert "Enable reaches on within 6 s" in text and "H2: PASS" in text


def test_h2_fails_on_a_jump_fault(tmp_path):
    hub = Hub(frames=[frame(state="off", fault="jump")])
    sp = tmp_path / "s.json"
    sp.write_text(json.dumps({"H0": "SKIP", "H1": "PASS", "H1a": "PASS", "H1b": "PASS"}))
    rc, text = go(env(hub), sp, cont="H2")
    assert rc == 1 and "ROLLBACK H2: power stop" in text


def test_h2_fails_when_enable_does_not_reach_on_in_six_seconds(tmp_path):
    hub = Hub(frames=[frame(state="off")])
    sp = tmp_path / "s.json"
    sp.write_text(json.dumps({"H0": "SKIP", "H1": "PASS", "H1a": "PASS", "H1b": "PASS"}))
    rc, text = go(env(hub), sp, cont="H2")
    assert rc == 1 and "within 6 s" in text


def test_h4_tracking_is_within_four_degrees(tmp_path):
    ok = math.radians(3.9)
    one_deg = [math.radians(1.0), 0, 0, 0, 0, 0]
    hub = Hub(frames=[frame(state="on", q=[0.0] * 6, qt=[ok, 0, 0, 0, 0, 0]), frame(q=[0.0] * 6), frame(q=one_deg)])  # track, then the probe
    sp = tmp_path / "s.json"
    sp.write_text(json.dumps({"H0": "SKIP", "H1": "PASS", "H1a": "PASS", "H1b": "PASS", "H2": "PASS", "H3": "PASS"}))
    rc, text = go(env(hub), sp, cont="H4")
    assert "max |qTarget − q| = 3.90°" in text and "H4: PASS" in text


def test_h4_fails_beyond_four_degrees(tmp_path):
    one_deg = [math.radians(1.0), 0, 0, 0, 0, 0]
    hub = Hub(frames=[frame(state="on", q=[0.0] * 6, qt=[math.radians(4.5), 0, 0, 0, 0, 0]), frame(q=[0.0] * 6), frame(q=one_deg)])
    sp = tmp_path / "s.json"
    sp.write_text(json.dumps({"H0": "SKIP", "H1": "PASS", "H1a": "PASS", "H1b": "PASS", "H2": "PASS", "H3": "PASS"}))
    rc, text = go(env(hub), sp, cont="H4")
    assert rc == 1 and "ROLLBACK H4: Stop" in text


def test_hp02_passes_on_a_rev_plus_two_with_only_host_keys_changed(tmp_path):
    q0 = [0.0] * 6
    hub = Hub(cal={"rev": 5, "turns": [0] * 6}, diff={"zero": [[0, 0], [1, 1]]}, frames=[frame(q=q0, state="off")])
    sp = tmp_path / "s.json"
    sp.write_text(json.dumps({"H0": "SKIP", "H1": "PASS", "H1a": "PASS", "H1b": "PASS", "H2": "PASS", "H3": "PASS", "H4": "PASS", "H5": "PASS",
                              "snap": {"rev": 5, "turns": [0] * 6, "q": q0}}))
    hub.cal = {"rev": 7, "turns": [0] * 6}
    rc, text = go(env(hub), sp, cont="H-P0-2")
    assert "rev +2" in text and "non-host keys bit-identical" in text and "H-P0-2: PASS" in text


def test_hp02_fails_when_a_non_host_key_changed_and_rolls_back_to_the_rev(tmp_path):
    q0 = [0.0] * 6
    hub = Hub(cal={"rev": 7, "turns": [0] * 6}, diff={"meta": [{}, {"x": 1}]}, frames=[frame(q=q0)])
    sp = tmp_path / "s.json"
    sp.write_text(json.dumps({"H0": "SKIP", "H1": "PASS", "H1a": "PASS", "H1b": "PASS", "H2": "PASS", "H3": "PASS", "H4": "PASS", "H5": "PASS",
                              "snap": {"rev": 5, "turns": [0] * 6, "q": q0}}))
    rc, text = go(env(hub), sp, cont="H-P0-2")
    assert rc == 1 and "changed non-host keys: ['meta']" in text and "cal restore 5 --expect-rev <current rev>" in text


def test_a_rerun_resumes_after_the_recorded_passes(tmp_path):
    sp = tmp_path / "s.json"
    sp.write_text(json.dumps({"H0": "SKIP", "H1": "PASS"}))
    rc, text = go(env(Hub(frames=[frame()])), sp)
    assert "== H0" not in text and "== H1  " not in text and "== H1a" in text and rc == 3


def test_the_emu_rehearsal_needs_an_emulator_hub(monkeypatch):
    with pytest.raises(SystemExit):
        R.main(["--machine", "emu"])


def test_h1_on_felix_checks_the_serial_port_owner_and_the_hub(tmp_path):
    cmds = []

    def felix(cmd):
        cmds.append(cmd)
        if "serial.owner" in cmd:
            return 0, '{"label": "com.stewart2.real"}'
        if "readlink" in cmd:
            return 0, "sp2-0123456789ab 0123456789ab"
        return 0, ""

    hub = Hub(frames=[frame()], hello={"kind": "real", "rig": "crank-level", "machineInfo": {"calibration": {"legacy": True}}})
    sp = tmp_path / "s.json"
    sp.write_text(json.dumps({"H0": "PASS"}))
    rc, text = go(env(hub, machine="felix", exec_felix=felix), sp, cont="H1")
    assert "[PASS] serial port free" in text and "[PASS] hello kind" in text and "[PASS] calibration legacy" in text
    assert "[PASS] serial.owner names the new hub" in text and "H1: PASS" in text
    assert "~/deploy/real -> sp2-0123456789ab (HEAD 0123456789ab)" in text or "$HOME/deploy/real -> sp2-0123456789ab (HEAD 0123456789ab)" in text


def test_the_felix_deploy_link_must_name_the_checkout_it_resolves_to(tmp_path):
    def felix(cmd):
        if "readlink" in cmd:
            return 0, "sp2-aaaaaaaaaaaa bbbbbbbbbbbb"  # the link and the HEAD disagree: the wrong checkout would run
        return 0, ""

    hub = Hub(frames=[frame()], hello={"kind": "real", "rig": "crank-level", "machineInfo": {"calibration": {"legacy": True}}})
    sp = tmp_path / "s.json"
    sp.write_text(json.dumps({"H0": "PASS"}))
    rc, text = go(env(hub, machine="felix", exec_felix=felix), sp, cont="H1")
    assert rc == 1 and "[FAIL] deploy link resolves" in text and "ROLLBACK H1" in text


def test_the_felix_deploy_path_is_derived_from_the_service_not_a_default():
    assert G.FELIX_DEPLOY == "$HOME/deploy/real" and G.SERVICE == "real"
    endpoints = json.loads((G.REPO / "deploy" / "endpoints.json").read_text())
    assert endpoints["services"][G.SERVICE]["label"] == "com.stewart2.real"  # the label the H1 owner check names


def test_h_p0_2_act_is_a_command_with_the_snapshot_theta_and_the_rev(tmp_path):
    st = {"snap": {"rev": 7, "turns": [0] * 6, "q": [0.0] * 6}}
    cmd = G.keep_command(env(Hub()), st)
    assert "cal zero --source manual --legs all" in cmd and "--expect-rev 7" in cmd and "--keep-fraction" in cmd
    assert cmd.count(",") == 5  # six θ values, written back as read (θ = 16 − q on the even legs, 16 + q on the odd: 16 at q 0)
    assert "--truth-deg 16.000000,16.000000" in cmd


def test_the_cli_keep_fraction_and_the_playground_reach_the_same_write(monkeypatch):
    """The same store write: the CLI's message and the playground's calrun.zero.apply (keep_fraction true) reach calverbs.zero_apply with
    the same arguments (calcrank.write is the one path for both)."""
    import threading
    from types import SimpleNamespace

    from host import calcrank, calverbs
    from host.client import cli

    calls = []
    monkeypatch.setattr(calverbs, "zero_apply", lambda *a, **k: calls.append((a, k)) or "wrote")
    cli_msg = cli.message(cli.parser().parse_args(["cal", "zero", "--source", "manual", "--legs", "all", "--truth-deg", "1,2,3,4,5,6",
                                                   "--expect-rev", "7", "--keep-fraction"]))
    page_msg = {"type": "calrun", "action": "zero.apply", "source": "manual", "legs": "all", "truth_deg": [1.0, 2.0, 3.0, 4.0, 5.0, 6.0],
                "expect_rev": 7, "keep_fraction": True}
    assert cli_msg == page_msg
    live = SimpleNamespace(crank=SimpleNamespace(eng=object(), lock=threading.Lock()))
    calcrank.write(live, "zero.apply", cli_msg)
    calcrank.write(live, "zero.apply", page_msg)
    assert len(calls) == 2 and calls[0] == calls[1]
    assert calls[0][0][3] == 7 and calls[0][0][4] is True  # expect_rev and keep_fraction, as the store write takes them


def test_the_units_probe_exits_zero_on_a_one_degree_move_and_one_on_a_wrong_one(tmp_path):
    ok_hub = Hub(frames=[frame(q=[0.0] * 6), frame(q=[math.radians(1.0), 0, 0, 0, 0, 0])])
    assert R.run_probe(env(ok_hub), "units", out=io.StringIO()) == 0
    assert ["legs", "move", "0", "1", "--peak", "3"] in ok_hub.calls
    bad_hub = Hub(frames=[frame(q=[0.0] * 6), frame(q=[math.radians(3.0), 0, 0, 0, 0, 0])])
    buf = io.StringIO()
    assert R.run_probe(env(bad_hub), "units", out=buf) == 1 and "[FAIL]" in buf.getvalue()


def test_the_units_probe_is_not_run_on_felix_and_exits_two(tmp_path):
    assert R.run_probe(env(Hub(), machine="felix"), "units", out=io.StringIO()) == 2


def test_the_keep_probe_writes_once_with_keep_fraction_and_exits_zero_on_a_clean_store_diff(tmp_path):
    q0 = [0.0] * 6
    hub = Hub(cal={"rev": 5, "turns": [0] * 6}, diff={"zero": [[0], [0]]}, frames=[frame(q=q0)])
    buf = io.StringIO()
    assert R.run_probe(env(hub), "keep", out=buf) == 0, buf.getvalue()
    assert len(hub.zero_calls) == 1
    call = hub.zero_calls[0]
    assert call[:2] == ["cal", "zero"] and "--keep-fraction" in call and "--expect-rev" in call and call[call.index("--expect-rev") + 1] == "5"
    assert call[call.index("--legs") + 1] == "all" and call[call.index("--truth-deg") + 1].count(",") == 5  # six θ, written back as read


def test_the_keep_probe_fails_on_a_non_host_key_change(tmp_path):
    hub = Hub(cal={"rev": 5, "turns": [0] * 6}, diff={"meta": [{}, {"x": 1}]}, frames=[frame(q=[0.0] * 6)])
    buf = io.StringIO()
    assert R.run_probe(env(hub), "keep", out=buf) == 1 and "changed non-host keys: ['meta']" in buf.getvalue()


def test_keep_theta_is_the_crank_map_inverse_of_the_readings():
    assert G.keep_theta([0.0] * 6) == "16.000000,16.000000,16.000000,16.000000,16.000000,16.000000"
