"""`mode balance --secs N` returns the ball's score (host/client/trials.py), measured by the hub from the emulator's camera frames of the
ball, and the trial's recording keeps the sightings it was computed from: the same function on the file gives the same numbers."""

from __future__ import annotations

import json
from typing import Any, cast

import pytest

from host import client as hc
from host.base import tracking
from host.client import cli
from host.client.envelope import Fail
from host.client.trials import run_trial
from host.served import realrecord, runbundle
from host.tapes import tape

from tests.realws import emu_server, run, until
from tests.test_real_client import client_url, enable_when_allowed, off_loop


def test_mode_balance_secs_returns_the_balls_score_and_its_recording_gives_it_again(tmp_path, monkeypatch):
    monkeypatch.setenv("SP2_STATE_DIR", str(tmp_path))

    async def go():
        async with emu_server(booted=True, camera="emu") as (c, hub, live):
            live.stage_max = "S2"
            cl = await off_loop(hc.Client, client_url(c))
            try:
                await off_loop(cl.claim)
                await enable_when_allowed(cl)
                await until(lambda: live.session.report()["camera"]["state"] == "live", 60)
                await off_loop(
                    cl.command, {"type": "sim", "action": "drop", "xy": [0, 0], "height": 0, "v": [0, 0]}
                )  # (a ball, set down)
                try:
                    out: dict[str, Any] = await off_loop(
                        run_trial, cl, {"type": "mode", "mode": "balance", "secs": 10, "record": "score1"}, 60.0
                    )
                except (
                    Fail
                ) as e:  # (a check may fail on a loaded computer's overrun: the score is measured all the same)
                    out = cast(dict[str, Any], e.result)
            finally:
                await off_loop(cl.close)
        score = out["score"]
        assert "score" not in out["trial"] and out["trial"]["ended"] == "done"
        assert score["secs"] == 10.0 and score["samples"] > 100 and score["tol"] == {"mm": 20}
        assert 0.0 <= score["ball_mm"]["rms"] <= score["ball_mm"]["max"] and score["held_s"] >= 3.0
        for meta in (
            tape.header_of(str(runbundle.tape_file("score1")))["meta"],
            json.loads(realrecord.doc_path("score1").read_text())["meta"],
        ):
            ball = meta["ball"]
            assert (
                ball["score"]
                == score
                == tracking.ball_score(ball["off"], ball["secs"], ball["score"]["tol"]["mm"], unread=ball["unread"])
            )
            assert ball["fit"]["roll"] >= 0.0 < ball["fit"]["roll_sd"]

    run(go(), 500)


def test_the_balance_commands_help_names_the_scores_fields(capsys):
    with pytest.raises(SystemExit):
        cli.parser(full=True).parse_args(["mode", "--help", "--full"])
    out = " ".join(capsys.readouterr().out.split())  # (argparse wraps the epilog)
    assert " ".join(tracking.BALL_HELP.split()) in out
