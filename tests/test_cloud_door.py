"""ssh_ (tools/cloud-lib.sh): when oscar's IP changes the warm box's SSH rule still names the old one and every ssh times out (255).
A connect failure checks the security group for the current /32 and, when it is missing, reopens it and retries once. Fake
aws/ssh/curl (test_cloud_stop.py): FAKE_DOOR_GATE = the box answers only after an authorize; FAKE_SSH_FAIL = ssh always fails."""

import subprocess

from test_cloud_stop import TOOLS, Env


def _ssh(e, n=1):
    script = f". {TOOLS}/cloud-lib.sh; tool=t; for i in $(seq {n}); do ssh_ ubuntu@203.0.113.9 true; echo rc=$?; done"
    return subprocess.run(["bash", "-c", script], env=e.env, capture_output=True, text=True, timeout=60)


def _count(e, word):
    return len([c for c in e.calls() if word in c])


def test_a_new_caller_ip_reopens_the_rule_and_the_ssh_is_retried_once(tmp_path):
    e = Env(tmp_path, FAKE_DOOR_GATE="1")
    r = _ssh(e)
    assert "rc=0" in r.stdout, (r.stdout, r.stderr)
    assert "not in the SSH rule; reopening" in r.stderr
    assert len(e.ssh_calls()) == 2 and _count(e, "authorize-security-group-ingress") == 1, (e.ssh_calls(), e.calls())


def test_a_failure_with_the_rule_in_place_is_returned_as_it_is(tmp_path):
    """A refusal or a remote 255 is not the rule's fault: no reopen, no second run of the caller's command."""
    e = Env(tmp_path, FAKE_SSH_FAIL="1")
    r = _ssh(e)
    assert "rc=255" in r.stdout and len(e.ssh_calls()) == 1 and _count(e, "authorize-security-group-ingress") == 0, (e.ssh_calls(), e.calls())


def test_the_rule_is_checked_once_in_a_row_not_on_every_failing_call(tmp_path):
    e = Env(tmp_path, FAKE_SSH_FAIL="1")
    r = _ssh(e, 3)
    assert r.stdout.count("rc=255") == 3 and _count(e, "describe-security-groups") == 1, e.calls()  # (cached for 15 s)


def test_a_door_that_could_not_be_checked_is_not_checked_again_for_a_minute(tmp_path):
    """No answer from checkip/aws (rc 2) was asked again on every failing ssh, 15 s of timeouts apiece."""
    e = Env(tmp_path, FAKE_SSH_FAIL="1")
    (tmp_path / "bin" / "curl").write_text(f'#!/bin/sh\necho x >> {tmp_path}/curl.log\nexit 6\n')
    r = _ssh(e, 4)
    assert r.stdout.count("rc=255") == 4 and len((tmp_path / "curl.log").read_text().split()) == 1, r.stderr
    assert _count(e, "describe-security-groups") == 0 and _count(e, "authorize") == 0


def test_a_working_ssh_never_touches_the_security_group(tmp_path):
    e = Env(tmp_path)
    r = _ssh(e)
    assert "rc=0" in r.stdout and _count(e, "security-group") == 0, e.calls()


def test_a_retry_that_fails_again_returns_its_own_status(tmp_path):
    e = Env(tmp_path, FAKE_DOOR_GATE="1", FAKE_SSH_FAIL="1")  # the box is down too: reopening does not help
    r = _ssh(e)
    assert "rc=255" in r.stdout and len(e.ssh_calls()) == 2 and _count(e, "authorize-security-group-ingress") == 1
