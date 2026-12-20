"""deploy/deploy-felix.sh end to end (tests/deploy_harness.py): a live switch is tagged and its tag pushed, a failed one rolls back to a
version that answers or stops the failed one, and stale assets, a missing environment, a dirty checkout or a refused harvest stop the
deploy before the switch."""

import os
import re
import subprocess

import pytest

from tests.deploy_harness import DEPLOY, felix_deploy, git_out, harvest, log_lines, switch_calls


def test_harvest_and_deploy_refuse_the_same_stale_assets(tmp_path):
    """Behaviour, not text: when source.assetsfresh says stale, harvest and the deploy both refuse with exit 4."""
    (tmp_path / "h").mkdir()
    (tmp_path / "d").mkdir()
    r_harvest, _ = harvest(tmp_path / "h", "motion_space.json  stale: rig.json", rc=1)
    r_deploy, deploys, _ = felix_deploy(tmp_path / "d", fresh_rc=1, fresh_msg="motion_space.json  stale: rig.json")
    assert r_harvest.returncode == 4 and r_deploy.returncode == 4, (r_harvest.stderr, r_deploy.stdout)
    assert not (deploys / "sim").exists()


def test_a_live_deploy_tags_the_switch_and_pushes_the_tag(tmp_path):
    """#170: a switch that answers makes an annotated deploy/<UTC>-<sha12> tag on the deployed commit, pushed to origin, and logs its name."""
    r, _, sha12 = felix_deploy(tmp_path, answers=True)
    assert r.returncode == 0, r.stdout + r.stderr
    repo = tmp_path / "repo"
    tags = git_out(repo, "tag", "-l", "deploy/*").split()
    assert len(tags) == 1 and re.fullmatch(rf"deploy/\d{{8}}T\d{{6}}Z-{sha12}", tags[0]), tags
    assert git_out(repo, "cat-file", "-t", tags[0]) == "tag"  # annotated, not a lightweight ref
    assert git_out(repo, "rev-parse", f"{tags[0]}^{{commit}}") == git_out(repo, "rev-parse", "HEAD")
    assert tags[0] in git_out(tmp_path, "--git-dir", str(tmp_path / "origin.git"), "tag", "-l").split()  # pushed
    last = log_lines(tmp_path)[-1]
    assert last["phase"] == "live" and last["tag"] == tags[0]
    assert f"tagged {tags[0]}" in r.stdout


def test_the_prepare_judges_with_the_repair_and_the_switch_without(tmp_path):
    """#467: freshness has one owner, source.assetsfresh. The prepare asks it in the staged checkout with --repair, so a collision.npz whose
    stamp alone is stale (the code it was stamped against moved) is restamped there, not served to a session that refuses to open; the switch
    asks it read-only: a repair (the delivery measurement is minutes of CPU) never runs in it."""
    r, _, _ = felix_deploy(tmp_path, answers=True)
    assert r.returncode == 0, r.stdout + r.stderr
    asks = [ln for ln in (tmp_path / "calls").read_text().splitlines() if "source.assetsfresh" in ln]
    mine = [ln for ln in switch_calls(tmp_path) if "source.assetsfresh" in ln]
    assert asks and mine and all("--repair" not in ln for ln in mine) and any("--repair" in ln for ln in asks), asks


def test_the_switch_calls_no_sync_build_or_repair(tmp_path):
    """The user's rule (2026-12-12): a deploy only switches. Everything slow is the prepare's (#13); the switch's uv calls may not sync."""
    r, deploys, sha12 = felix_deploy(tmp_path, svc="real", answers=True)
    assert r.returncode == 0, r.stdout + r.stderr
    mine = switch_calls(tmp_path)
    assert mine and not [c for c in mine if c.startswith(("npm", "uv sync")) or "--repair" in c or "worktree" in c], (
        mine
    )
    assert [c for c in mine if c.startswith("lsof ")], (
        mine
    )  # camd's restart asked the stand-in, never this Mac's lsof (#1071)
    before = (tmp_path / "calls").read_text().split("== switch ==")[0]
    assert (
        "host.server --check --machine emu" in before
    )  # the prepare warmed the release's caches (deploy.warm_cmd): the switch's check is the warm one
    listed = git_out(tmp_path / "repo", "worktree", "list", "--porcelain")
    paths = {
        os.path.realpath(line.removeprefix("worktree ")) for line in listed.splitlines() if line.startswith("worktree ")
    }
    assert paths == {str((tmp_path / "repo").resolve()), str((deploys / f"sp2-{sha12}").resolve())}


def test_a_switch_that_was_not_prepared_is_refused_at_once_and_names_the_prepare(tmp_path):
    r, deploys, sha12 = felix_deploy(tmp_path, answers=True, prepare=False)
    assert r.returncode == 3 and "not prepared" in r.stdout, r.stdout + r.stderr
    assert f'jobdesk run --why "prepare {sha12}" -c 4 -- sh deploy/deploy-felix.sh --prepare-only {sha12}' in r.stdout
    assert not (deploys / "sim").exists() and not (deploys / f"sp2-{sha12}").exists()
    assert not [
        c for c in (tmp_path / "calls").read_text().splitlines() if "--frozen" in c or "sync" in c
    ]  # not even a gate or a check ran


def test_the_prepare_refuses_a_commit_with_no_daemon_cached_before_any_slow_step(tmp_path):
    """#1522: the switch refuses a commit whose rtcore daemon is not cached (rc 5), but only after the prepare has passed. The prepare runs the
    same daemon check first, so the missing daemon is found and named (`jobdesk deploy-build`) before the sync, the freshness judge or the build."""
    r, deploys, sha12 = felix_deploy(tmp_path, daemon=False)
    assert r.returncode == 1, r.stdout + r.stderr
    assert "no rtcore daemon" in r.stdout + r.stderr and "jobdesk deploy-build" in r.stdout + r.stderr, (
        r.stdout + r.stderr
    )
    calls = (tmp_path / "calls").read_text()
    assert "uv sync" not in calls and "assetsfresh" not in calls, calls
    assert not (deploys / f"sp2-{sha12}").exists()


def test_the_prepare_refuses_any_mac_but_felix_too(tmp_path):
    env = {
        **os.environ,
        "HOME": str(tmp_path),
        "SP2_PLAT_MACHINE": "oscar",
        "HWC_DEPLOY_LOCKED": "1",
        "SP2_DEPLOY_DIR": str(tmp_path / "d"),
    }
    r = subprocess.run(
        ["sh", str(DEPLOY / "deploy-felix.sh"), "--prepare-only", "main"],
        env=env,
        capture_output=True,
        text=True,
        timeout=30,
    )
    assert r.returncode == 64 and "run on felix, this is oscar" in r.stderr and not (tmp_path / "d").exists()


def test_a_deploy_that_rolls_back_makes_no_tag(tmp_path):
    r, _, _ = felix_deploy(tmp_path, prev_answers=True)
    assert r.returncode == 6, r.stdout + r.stderr
    assert git_out(tmp_path / "repo", "tag", "-l", "deploy/*") == ""
    assert git_out(tmp_path, "--git-dir", str(tmp_path / "origin.git"), "tag", "-l") == ""


def test_a_refused_tag_push_leaves_the_deploy_live_and_says_so(tmp_path):
    """The switch is live and answered: a tag that cannot be pushed is logged as none and named in the message, exit stays 0."""
    r, deploys, sha12 = felix_deploy(tmp_path, answers=True, reject_push=True)
    assert r.returncode == 0, r.stdout + r.stderr
    assert os.readlink(deploys / "sim") == f"sp2-{sha12}"
    assert log_lines(tmp_path)[-1]["phase"] == "live" and log_lines(tmp_path)[-1]["tag"] == "none"
    assert "the tag deploy/" in r.stdout and "was not made or pushed" in r.stdout


def test_first_deploy_failure_rolls_back_to_the_twins_checkout(tmp_path):
    r, deploys, sha12 = felix_deploy(
        tmp_path, prev_answers=True
    )  # the twin's checkout answers its own sha: the rollback is live
    assert r.returncode == 6, r.stdout + r.stderr
    assert os.readlink(deploys / "sim") == "sp2-live"  # the switch went back: the twin's checkout serves again
    assert "kickstart -k gui/" in (tmp_path / "calls").read_text()
    last = log_lines(tmp_path)[-1]
    assert (
        last["phase"] == "rolled_back"
        and last["to"] == "sp2-live"
        and last["live"] is True
        and last["prev"]
        == subprocess.run(
            ["git", "-C", str(deploys / "sp2-live"), "rev-parse", "--short=12", "HEAD"], capture_output=True, text=True
        ).stdout.strip()
    )


def test_first_deploy_with_nothing_before_stops_the_failed_version(tmp_path):
    r, deploys, _ = felix_deploy(tmp_path, live=False)
    assert r.returncode == 6, r.stdout + r.stderr
    assert (
        "bootout gui/" in (tmp_path / "calls").read_text()
    )  # no version to go back to: the failed one is stopped, not left serving
    last = log_lines(tmp_path)[-1]
    assert last["phase"] == "rolled_back" and last["to"] == "none" and last["live"] is False


def test_a_rollback_to_a_version_that_does_not_answer_is_not_reported_live(tmp_path):
    """audit-5: the restored version is polled like the new one. The previous checkout does not answer: exit 8, logged live false,
    and the symlink points at it (nothing serves the sha it was asked to)."""
    r, deploys, sha12 = felix_deploy(tmp_path)  # the twin's checkout (prev_answers unset) answers nothing
    assert r.returncode == 8, r.stdout + r.stderr
    assert "does not answer" in r.stdout and "nothing is serving" in r.stdout
    assert os.readlink(deploys / "sim") == "sp2-live"
    last = log_lines(tmp_path)[-1]
    assert last["phase"] == "rolled_back" and last["to"] == "sp2-live" and last["live"] is False
    assert git_out(tmp_path / "repo", "tag", "-l", "deploy/*") == ""


def test_a_switch_whose_rollback_target_is_gone_is_refused_before_it(tmp_path):
    r, deploys, _ = felix_deploy(tmp_path, link="sp2-gone")
    assert r.returncode == 2 and "is gone" in r.stdout, r.stdout + r.stderr
    assert os.readlink(deploys / "sim") == "sp2-gone"  # nothing switched
    calls = (tmp_path / "calls").read_text()
    assert "kickstart" not in calls and "bootout" not in calls
    last = log_lines(tmp_path)[-1]
    assert last["phase"] == "refused" and last["gate"]["code"] == "no_rollback_target"


@pytest.mark.parametrize("svc", ["sim", "real", "camd"])
def test_stale_assets_stop_the_deploy_before_the_switch(tmp_path, svc):
    r, deploys, _ = felix_deploy(tmp_path, svc=svc, answers=True, fresh_rc=1)
    assert r.returncode == 4 and "stale assets" in r.stdout, r.stdout + r.stderr
    assert not (deploys / svc).exists() and "kickstart" not in (tmp_path / "calls").read_text()


def test_the_check_sees_the_environment_the_service_gets(tmp_path):
    """The check runs under the service's environment (hwc's ops_service_env and deploy/hooks/env.sh, as service-host.sh reads it): the file's rig, machine and camera;
    a stray echo in the file is not part of a value; the state dir is the one the service would use."""
    (tmp_path / "state/env").mkdir(parents=True)
    (tmp_path / "state/env/sim.env").write_text(
        'export SP2_RIG=platform\nexport SP2_MACHINE="real:/dev/x"\nexport SP2_CAMERA=usb:1\necho noise\n'
    )
    felix_deploy(tmp_path, env_file=None)
    assert "--check --machine real:/dev/x --camera usb:1" in (tmp_path / "calls").read_text()
    assert (
        tmp_path / "check-env"
    ).read_text().strip() == f"rig=platform machine=real:/dev/x camera=usb:1 state={tmp_path / 'state' / 'sim'}"


def test_a_service_without_its_environment_file_is_refused_before_the_switch(tmp_path):
    r, deploys, _ = felix_deploy(tmp_path, env_file=None)
    assert r.returncode == 5 and "no environment for sim" in r.stdout, r.stdout + r.stderr
    assert not (deploys / "sim").exists() and "kickstart" not in (tmp_path / "calls").read_text()


@pytest.mark.parametrize("svc", ["sim", "real", "camd"])
def test_an_empty_stale_verdict_still_refuses(tmp_path, svc):
    """A judge that exits 1 with no output is a stale verdict, not a pass."""
    r, deploys, _ = felix_deploy(tmp_path, svc=svc, answers=True, fresh_rc=1, fresh_msg="")
    assert r.returncode == 4 and "without output" in r.stdout, r.stdout + r.stderr
    assert not (deploys / svc).exists()


@pytest.mark.parametrize("svc", ["sim", "real", "camd"])
def test_a_crashed_freshness_judge_stops_the_deploy_without_calling_it_stale(tmp_path, svc):
    """A crash (exit 2) is the judge failing, not a stale product: exit 1, nothing switched, the log says it crashed."""
    r, deploys, _ = felix_deploy(
        tmp_path, svc=svc, answers=True, fresh_rc=2, fresh_msg="Traceback (most recent call last): boom"
    )
    assert r.returncode == 1 and "freshness check failed" in r.stdout and "not a stale product" in r.stdout, (
        r.stdout + r.stderr
    )
    assert not (deploys / svc).exists() and "kickstart" not in (tmp_path / "calls").read_text()
    assert log_lines(tmp_path)[-1]["gate"]["code"] == "freshness_check_failed"


@pytest.mark.parametrize("svc", ["sim", "real", "camd"])
def test_a_deploy_that_answers_goes_live(tmp_path, svc):
    r, deploys, sha12 = felix_deploy(tmp_path, svc=svc, answers=True)
    assert r.returncode == 0, r.stdout + r.stderr
    assert os.readlink(deploys / svc) == f"sp2-{sha12}"
    tail = (
        ["live", "camd"] if svc == "real" else ["live"]
    )  # (a real deploy then logs camd's restart, #368: nothing after it)
    assert [x["phase"] for x in log_lines(tmp_path)][-len(tail) :] == tail


@pytest.mark.parametrize("svc", ["sim", "real", "camd"])
def test_a_dirty_staged_checkout_is_refused_with_exit_7_before_the_switch(tmp_path, svc):
    """A staged checkout with a stray file would serve a -dirty commit: exit 7, nothing switched, nothing started."""
    r, deploys, _ = felix_deploy(tmp_path, svc=svc, answers=True, dirty=True)
    assert r.returncode == 7 and "is not clean" in r.stdout and "stray.txt" in r.stdout, r.stdout + r.stderr
    assert not (deploys / svc).exists() and "kickstart" not in (tmp_path / "calls").read_text()


def test_real_refuses_a_sim_that_does_not_serve_an_ancestor(tmp_path):
    """real may lag sim, never lead it: the sim hub serves a commit HEAD is not an ancestor of, so real is refused before anything is staged."""
    r, deploys, _ = felix_deploy(tmp_path, svc="real", answers="ffffffffffff")
    assert r.returncode == 2 and "deploy sim first" in r.stdout, r.stdout + r.stderr
    assert not (deploys / "real").exists() and log_lines(tmp_path)[-1]["gate"]["code"] == "real_ahead_of_sim"


@pytest.mark.parametrize("svc", ["sim", "real", "camd"])
def test_a_refused_harvest_stops_the_prepare_and_says_so(tmp_path, svc):
    """prepare --assets-from a lane whose products the staged checkout judges stale: the harvest's own exit (4) is the prepare's, logged as harvest_refused."""
    lane = tmp_path / "lane"
    (lane / "web/assets").mkdir(parents=True)
    (lane / "web/assets/rig.json").write_text("{}")
    r, deploys, _ = felix_deploy(
        tmp_path,
        svc=svc,
        answers=True,
        repair_rc=1,
        repair_msg="motion_space.json  stale: rig.json",
        prepare_args=("--assets-from", str(lane)),
    )
    assert r.returncode == 4 and "stale for" in r.stderr, r.stdout + r.stderr
    assert not (deploys / svc).exists() and "kickstart" not in (tmp_path / "calls").read_text()
    last = log_lines(tmp_path)[-1]
    assert last["phase"] == "prepare_refused" and last["gate"]["code"] == "harvest_refused"


def test_build_assets_builds_outside_the_prepare_and_switches_nothing(tmp_path):
    """#830: npm run assets runs in a worktree of its own under no deploy lock, before the prepare; the prepare itself builds nothing."""
    r, deploys, sha12 = felix_deploy(
        tmp_path, answers=True, fresh_rc=1, prepare_args=("--build-assets",), only_prepare=True
    )
    assert r.returncode == 0 and "prepared" in r.stdout, r.stdout + r.stderr
    assert not (deploys / "sim").exists() and "kickstart" not in (tmp_path / "calls").read_text()
    assert "npm run assets" in (tmp_path / "calls").read_text()
    assert (
        "kept-by-judge=1" in (tmp_path / "calls").read_text()
    )  # #832: the build takes a kept search the judge accepts
    assert [x["phase"] for x in log_lines(tmp_path)] == [
        "preparing",
        "prepared",
    ]  # no `building` phase inside the locked prepare
    assert (
        not (deploys / f"sp2-{sha12}" / "built.marker").exists()
        and (tmp_path / "state/logs" / f"assets-{sha12}.log").exists()
    )
    assert not (tmp_path / ".cache/sp2-build" / sha12).exists()  # the build worktree goes once the set is kept


def test_an_asset_build_repairs_a_copy_one_repair_from_fresh_instead_of_building(tmp_path):
    """#915: no whole set is fresh, felix holds one a repair away (a stale delivery table): taken, repaired, kept, and nothing is built."""
    r, _, sha12 = felix_deploy(
        tmp_path, answers=True, fresh_rc=1, felix_copy="repairable", prepare_args=("--build-assets",), only_prepare=True
    )
    calls = (tmp_path / "calls").read_text()
    assert r.returncode == 0 and "prepared" in r.stdout, r.stdout + r.stderr
    assert "assets-pull --repairable felix" in calls and "npm run assets" not in calls and "built-over=" not in calls, (
        calls
    )
    assert (tmp_path / "state/logs" / f"repair-{sha12}.log").exists() and not (
        tmp_path / "state/logs" / f"assets-{sha12}.log"
    ).exists()


def test_an_asset_build_builds_from_an_empty_tree_when_the_repair_cannot_make_the_copy_fresh(tmp_path):
    """#915: the taken copy is still refused after the repair, so it is built, and nothing of the copy is under the build."""
    r, _, _ = felix_deploy(
        tmp_path, answers=True, fresh_rc=1, felix_copy="beyond", prepare_args=("--build-assets",), only_prepare=True
    )
    calls = (tmp_path / "calls").read_text()
    assert r.returncode == 0, r.stdout + r.stderr
    assert "assets-pull --repairable felix" in calls and "built-over=web/assets/rig.json\n" in calls, calls


def test_an_asset_build_in_a_job_too_small_for_its_processes_is_refused_before_it_starts(tmp_path):
    """The build runs in the job's grant: held for a plain prepare (0.6 GB) it ran single-process for hours. The task's short form is the long one."""
    env = {
        **os.environ,
        "HOME": str(tmp_path),
        "HWC_DEPLOY_LOCKED": "1",
        "SP2_DEPLOY_DIR": str(tmp_path / "d"),
        "SP2_LANE_HELD": "2",
    }
    for argv in (["--prepare-only", "main", "--build-assets"], ["--build-assets", "main"]):
        r = subprocess.run(
            ["sh", str(DEPLOY / "deploy-felix.sh"), *argv], env=env, capture_output=True, text=True, timeout=30
        )
        assert r.returncode == 64 and "jobdesk deploy-build" in r.stderr, (argv, r.stdout, r.stderr)
    assert not (tmp_path / "d").exists()


def test_a_real_deploy_restarts_camd_and_waits_for_its_new_sha(tmp_path):
    """#368: camd runs ~/deploy/real's code from its Terminal loop, which restarts it only when it exits; a REAL deploy ends the running
    camd and waits for /status to answer the deploy's sha (12-05: camd kept tracking the old board, 0 corners, until killed by hand)."""
    pid = int(
        subprocess.run(
            ["sh", "-c", "sleep 60 >/dev/null 2>&1 & echo $!"], capture_output=True, text=True, check=True
        ).stdout
    )  # (detached: no zombie)
    try:
        r, _, sha12 = felix_deploy(tmp_path, svc="real", answers=True, camd_pid=pid)
        assert r.returncode == 0, r.stdout + r.stderr
        assert (
            f"camd: restarted at {sha12}" in r.stdout
            and subprocess.run(["kill", "-0", str(pid)], capture_output=True).returncode != 0
        )
        assert [x["restarted"] for x in log_lines(tmp_path) if x["phase"] == "camd"] == [True]
    finally:
        subprocess.run(["kill", str(pid)], capture_output=True)


def test_a_live_deploy_writes_the_camd_launcher_it_ships_and_says_the_loop_must_restart(tmp_path):
    """#548: the live step writes ~/sp2-state/camd.command from the deployed checkout's deploy/camd.command and says camd's Terminal loop
    must restart. The running loop does not swap its own copy: a deploy cannot do that, so it says so."""
    r, _, _ = felix_deploy(tmp_path, svc="sim", answers=True)
    assert r.returncode == 0, r.stdout + r.stderr
    assert (tmp_path / "sp2-state" / "camd.command").read_text() == (DEPLOY / "camd.command").read_text()
    assert "camd's Terminal loop must restart" in r.stdout


def test_a_rolled_back_deploy_leaves_the_camd_launcher_alone(tmp_path):
    r, _, _ = felix_deploy(
        tmp_path, svc="sim", prev_answers=True
    )  # the new version does not answer: the twin's checkout does, so the rollback is live (rc 6)
    assert r.returncode == 6, r.stdout + r.stderr
    assert not (tmp_path / "sp2-state" / "camd.command").exists()


def test_a_staged_build_submits_the_full_build_as_a_task_of_its_own_and_waits(tmp_path):
    """deploy-build was one task sized by its rarest step: it waited for 5.7 GB to copy what was already built (12-14)."""
    r, _, sha12 = felix_deploy(tmp_path, fresh_rc=1, build_args=("--staged", "HEAD"))
    assert r.returncode == 0, r.stdout + r.stderr
    calls = (tmp_path / "calls").read_text()
    full = git_out(tmp_path / "repo", "rev-parse", "HEAD")
    assert (
        f"jobdesk asset-full {full} --why full asset build {sha12} --no-wait" in calls and "jobdesk wait 7" in calls
    ), calls
    assert (
        calls.index("jobdesk wait 7") < calls.index("kept-by-judge=1") and calls.count("kept-by-judge=") == 1
    )  # built once, in that task
    assert not (tmp_path / ".cache/sp2-build" / sha12).exists()


def test_a_staged_build_one_repair_from_fresh_submits_nothing(tmp_path):
    r, _, _ = felix_deploy(tmp_path, fresh_rc=1, felix_copy="repairable", build_args=("--staged", "HEAD"))
    assert r.returncode == 0, r.stdout + r.stderr
    assert "jobdesk" not in (tmp_path / "calls").read_text()
