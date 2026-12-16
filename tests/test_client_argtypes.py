"""host/client/argtypes.py: what the command line's value types accept and refuse (usage errors, never a traceback), and the bounds at the prompt."""

import argparse

import pytest

from host.client import argtypes, cli
from host.client.help import unsplit
from host.contract import verbs
from host.routines import generators


def test_a_six_value_type_takes_exactly_six_numbers():
    parse = argtypes.floats(6)
    assert parse("1,2,3,4,5,6") == [1.0, 2.0, 3.0, 4.0, 5.0, 6.0]
    with pytest.raises(argparse.ArgumentTypeError, match="6 comma-separated"):
        parse("1,2,3")


def test_one_integer_is_every_legs_and_six_are_each_legs_and_other_counts_are_refused():
    assert argtypes.ma6("5") == [5] * 6
    assert argtypes.ma6("1,2,3,4,5,6") == [1, 2, 3, 4, 5, 6]
    with pytest.raises(argparse.ArgumentTypeError, match="6 comma-separated integers"):
        argtypes.ma6("1,2,3")


def test_a_target_is_home_or_one_number_or_six():
    assert argtypes.rig_target("home") == "home"
    assert argtypes.rig_target("7") == 7.0
    assert argtypes.rig_target("1,2,3,4,5,6") == [1.0, 2.0, 3.0, 4.0, 5.0, 6.0]
    with pytest.raises(argparse.ArgumentTypeError, match="one number, or six"):
        argtypes.rig_target("1,2")


def test_a_bound_is_inclusive_at_both_ends_and_checks_every_value_of_a_list():
    a = verbs.Arg("x", "pose", lo=-1.0, hi=2.0)
    checked = argtypes.bounded(argtypes.floats(2), a)
    assert checked("-1,2") == [-1.0, 2.0]  # the bounds themselves are inside
    with pytest.raises(argparse.ArgumentTypeError, match="not 2.5"):
        checked("0,2.5")
    with pytest.raises(argparse.ArgumentTypeError, match="not -1.5"):
        checked("-1.5,0")
    assert argtypes.bounded(float, verbs.Arg("y", "num")) is float  # no bound: the converter itself


def test_a_missing_or_malformed_file_is_a_usage_error_with_its_path(tmp_path):
    missing, bad = tmp_path / "none.json", tmp_path / "bad.json"
    bad.write_text("{")
    for f in (missing, bad):
        with pytest.raises(argparse.ArgumentTypeError, match=str(f)):
            argtypes.json_file(str(f))
    with pytest.raises(argparse.ArgumentTypeError, match=str(missing)):
        argtypes.blob_file(str(missing))
    ok = tmp_path / "ok.json"
    ok.write_text('{"a": 1}')
    assert argtypes.json_file(str(ok)) == {"a": 1}


def test_key_value_pairs_are_numbers_where_they_parse_and_text_otherwise():
    assert argtypes.params(["a=1.5", "b=x"]) == {"a": 1.5, "b": "x"}
    with pytest.raises(argparse.ArgumentTypeError, match="key=value"):
        argtypes.params(["nokey"])


def test_key_value_pairs_read_true_false_and_comma_lists():
    assert argtypes.params(["end=true", "on=false", "xy=40,-5", "dir=0,0,-1", "speed=terminal", "v=1,x"]) == {
        "end": True,
        "on": False,
        "xy": [40.0, -5.0],
        "dir": [0.0, 0.0, -1.0],
        "speed": "terminal",
        "v": "1,x",  # (not a list of numbers: the text, which the hand refuses)
    }


@pytest.mark.parametrize("text", ["nan", "inf", "-inf", "1e999", "1,nan", "0,inf"])
def test_a_number_the_wire_cannot_carry_is_a_usage_error(text):
    """nan/inf are not JSON: the hub refuses the whole line (`refused`, re null) and the client could not tie it to its command (a trial waited
    out its timeout, an idle mode said ok having done nothing)."""
    for parse in (argtypes.floats(2), argtypes.TYPES["num"], argtypes.rig_target):
        with pytest.raises((argparse.ArgumentTypeError, ValueError)):
            parse(text)
    assert argtypes.params([f"x={text}"]) == {
        "x": text
    }  # (a pair that is no finite number stays the text; the host's type check names it)


def test_a_json_argument_is_given_in_place_or_in_a_file(tmp_path):
    f = tmp_path / "p.json"
    f.write_text('{"amp": 5}')
    assert argtypes.json_arg("{}") == {} and argtypes.json_arg(' {"amp": 3.5, "hz": 0.3}') == {"amp": 3.5, "hz": 0.3}
    assert argtypes.json_arg(str(f)) == {"amp": 5}
    with pytest.raises(argparse.ArgumentTypeError, match="not JSON"):
        argtypes.json_arg("{amp:")
    with pytest.raises(argparse.ArgumentTypeError, match="no.json"):
        argtypes.json_arg(str(tmp_path / "no.json"))


def test_a_json_list_is_given_in_place_too():
    """b62ef2322: a value that starts with [ is JSON in place (a list argument), not a file name."""
    assert argtypes.json_arg("[1, 2]") == [1, 2] and argtypes.json_arg(" []") == []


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
    for g in generators.catalogue():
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
    assert "[--routine NAME]" in top and "the sliders' target" not in top and len(top) < len(long) / 2
    move = _help(capsys, "move", "--help")
    assert "a certified move" in move and "follow_deg" not in move and "`--help --full`" in move
    assert "follow_deg" in _help(capsys, "move", "--help", "--full")
    assert "result.score" not in _help(capsys, "script", "pause", "--help", "--full")  # (it returns no score)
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
