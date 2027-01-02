"""host/client/argtypes.py: the platform's value types, and the help and usage errors of its command line."""

import argparse

import pytest
from hwc.client.usage import unsplit
from hwc.serve.routines.generators import catalogue

from host import routines
from host.client import argtypes, cli


def test_one_integer_is_every_legs_and_six_are_each_legs_and_other_counts_are_refused():
    assert argtypes.ma6("5") == [5] * 6
    assert argtypes.ma6("1,2,3,4,5,6") == [1, 2, 3, 4, 5, 6]
    with pytest.raises(argparse.ArgumentTypeError, match="6 comma-separated integers"):
        argtypes.ma6("1,2,3")


def test_a_target_is_home_or_a_six_value_pose():
    assert argtypes.pose_target("home") == "home"
    assert argtypes.pose_target("1,2,3,4,5,6") == [1.0, 2.0, 3.0, 4.0, 5.0, 6.0]
    for text in ("7", "1,2"):
        with pytest.raises(argparse.ArgumentTypeError, match="6 comma-separated"):
            argtypes.pose_target(text)


@pytest.mark.parametrize("text", ["nan", "inf", "-inf", "1e999", "1,nan", "0,inf"])
def test_a_number_the_wire_cannot_carry_is_a_usage_error(text):
    """nan/inf are not JSON: the hub refuses the whole line (`refused`, re null) and the client could not tie it to its command (a trial waited
    out its timeout, an idle mode said ok having done nothing)."""
    for parse in (argtypes.TYPES["num"], argtypes.pose_target):
        with pytest.raises((argparse.ArgumentTypeError, ValueError)):
            parse(text)


def test_help_prints_at_the_top_and_for_every_command(capsys):
    """A literal % in a verb row's summary made argparse raise instead of printing `--help`."""
    for words in [[]] + [words for words, _row in cli.commands()]:
        with pytest.raises(SystemExit) as stop:
            cli.parser().parse_args([*words, "--help"])
        assert stop.value.code == 0, words
    capsys.readouterr()


def test_a_json_argument_also_takes_key_value_pairs_and_compile_help_lists_every_generators_defaults(capsys):
    """#686: a cold agent needed a JSON file for any parameter and learnt the generators only from a refused compile."""
    ns = cli.parser().parse_args(["routines", "compile", "wave", "--params", "hz=0.4", "secs=5", "amp=1,2,3,4,5,6"])
    assert cli.message(ns)["params"] == {"hz": 0.4, "secs": 5.0, "amp": [1.0, 2.0, 3.0, 4.0, 5.0, 6.0]}
    assert cli.message(cli.parser().parse_args(["routines", "compile", "wave", "--params", "{}"]))["params"] == {}
    with pytest.raises(SystemExit):
        cli.parser().parse_args(["routines", "compile", "wave", "--params", "hz=0.4", "junk"])
    capsys.readouterr()
    with pytest.raises(SystemExit):
        cli.parser().parse_args(["routines", "compile", "--help"])
    text = capsys.readouterr().out
    for g in catalogue(routines.generators()):
        assert f"  {g['name']}: " in text and all(f"{p['key']}=" in text for p in g["params"])
    assert "secs=20 [1..600 s]" in text  # (said once, short: #1022)


def test_a_usage_error_says_how_the_command_is_written(capsys):
    with pytest.raises(SystemExit):
        cli.parser().parse_args(["sim", "place", "--at", "1,2"])
    assert "written `xy=1,2`" in capsys.readouterr().out


def test_a_command_handed_over_as_one_word_is_read_as_its_words(capsys):
    """zsh does not split a variable: two cold agents' loops over commands sent each as the command's name, ten refusals."""
    heads = {"sim", "mode", "status"}
    assert unsplit(["--hub", "emu:1", "sim place", "xy=0,0"], heads) == ["--hub", "emu:1", "sim", "place", "xy=0,0"]
    assert unsplit(["--hub=emu:1", "--timeout", "5", "mode --help"], heads) == [
        "--hub=emu:1",
        "--timeout",
        "5",
        "mode",
        "--help",
    ]
    for left in (["--hub", "a b", "status"], ["sim", "place a"], ["no such"], ["status"], [], ["--hub"]):
        assert unsplit(left, heads) == left  # (only the command's own word, and only one that starts with a command)
    with pytest.raises(SystemExit) as e:
        cli.main(["sim place --help"])
    assert e.value.code == 0 and "sim place" in capsys.readouterr().out


def test_a_summarys_lines_stay_lines_in_its_own_help_and_the_listing_takes_the_first(capsys):
    with pytest.raises(SystemExit):
        cli.parser().parse_args(["mode", "--help"])
    assert "\n  sim place xy=-35,0\n" in capsys.readouterr().out  # (the example, on its own line)
    with pytest.raises(SystemExit):
        cli.parser().parse_args(["--help"])
    assert "a ball trial" not in capsys.readouterr().out


def _help(capsys, *argv) -> str:
    with pytest.raises(SystemExit):
        cli.parser("--full" in argv).parse_args([*argv])
    return " ".join(capsys.readouterr().out.split())  # (argparse wraps)


def test_a_listing_says_usage_and_the_scores_fields_come_with_full(capsys):
    """An agent reads `--help` to write the next command: the prose and the reply's glossary are behind --full."""
    top, long = _help(capsys, "--help"), _help(capsys, "--help", "--full")
    assert "--target x,y,z,roll,pitch,yaw|home" in top and "a certified move" not in top and "a certified move" in long
    assert "[--routine NAME]" in top and "Stream the target pose" not in top and len(top) < len(long) / 2
    move = _help(capsys, "move", "--help")
    assert "a certified move" in move and "follow_deg" not in move and "`--help --full`" in move
    assert "follow_deg" in _help(capsys, "move", "--help", "--full")
    assert "result.score" not in _help(capsys, "stop-script", "--help", "--full")  # (it returns no score)
    assert "level [roll, pitch]" in _help(capsys, "status", "--help")
    ball = _help(capsys, "mode", "--help")
    assert (
        "held_s = longest stretch" in ball
        and "untracked_s" not in ball
        and "untracked_s" in _help(capsys, "mode", "--help", "--full")
    )


def test_run_and_compile_help_give_a_command_line_way_to_a_routine_on_any_hub(capsys):
    """A cold agent read that routines are compiled on a web page, recorded hand-made moves instead and was scored 0."""
    run = _help(capsys, "run", "--help")
    assert (
        "`routines compile`, then `routines save NAME --compiled ID`" in run
        and "--record ID" in run
        and "Give that recording name to `runs get`" in run
    )
    assert "runs no simulation" not in _help(capsys, "routines", "compile", "--help")
