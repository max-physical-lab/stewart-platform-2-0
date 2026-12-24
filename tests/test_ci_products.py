"""tools/ci_products.py (#123): only a stale delivery JSON or ball lag JSON is rebuilt in the CI checkout, then judged again; any other stale product
stays stale with its reason; a crashed judge is exit 2. The judge and the rebuild are the fakes here; the line formats are the judge's."""

from tools import ci_products as cp

DELIVERY_REPORT = (
    "delivery.json      stale: timing (the timing model changed) abc123 (host.session.delivery; `npm run delivery`)"
)
DELIVERY_GATE = (
    "stale assets (check: delivery, host/machine/timing.py; "
    '`jobdesk run --why "Refresh delivery timing" -- npm run delivery`): '
    "delivery.json is stale (the timing model changed): run `uv run python -m host.session.delivery`"
)
LAG_REPORT = "ball_lag.json      stale: term balls; code changed since abc123 (host.session.balllag; `npm run lag`)"
LAG_GATE = (
    "stale assets (check: ball lag, host/machine/balllag.py; `npm run lag`): assets/ball_lag.json is stale (term balls)"
)
SPACE = "stale assets (check: motion space, source/assetsfresh.py constrained): stewart.xml is not constrained: run `npm run space`"


def sequence(*results):
    it = iter(results)
    calls = []

    def judge():
        calls.append(1)
        return next(it)

    judge.calls = calls
    return judge


def test_a_stale_delivery_alone_is_rebuilt_and_judged_again():
    judge = sequence((1, DELIVERY_REPORT + "\n" + DELIVERY_GATE + "\n"), (0, ""))
    rebuilt = []
    assert cp.run(judge, lambda _: rebuilt.append(1) or 0) == 0
    assert rebuilt == [1] and len(judge.calls) == 2


def test_a_stale_delivery_whose_rebuild_fails_is_a_failure():
    assert cp.run(sequence((1, DELIVERY_GATE)), lambda _: 3) == 1


def test_a_delivery_still_stale_after_the_rebuild_is_a_failure_with_its_reason(capsys):
    assert cp.run(sequence((1, DELIVERY_GATE), (1, DELIVERY_GATE)), lambda _: 0) == 1
    assert "delivery.json is stale" in capsys.readouterr().err


def test_an_expensive_stale_product_is_not_rebuilt_and_fails_with_its_reason(capsys):
    rebuilt = []
    assert cp.run(sequence((1, SPACE + "\n" + DELIVERY_GATE)), lambda _: rebuilt.append(1) or 0) == 1
    assert rebuilt == [] and "npm run space" in capsys.readouterr().err


def test_a_crashed_judge_is_exit_2_and_never_a_rebuild():
    rebuilt = []
    assert cp.run(sequence((2, "Traceback (most recent call last):\n")), lambda _: rebuilt.append(1) or 0) == 2
    assert rebuilt == []


def test_fresh_is_zero_with_no_rebuild():
    rebuilt = []
    assert cp.run(sequence((0, "")), lambda _: rebuilt.append(1) or 0) == 0 and rebuilt == []


def test_cheap_only_needs_every_line_to_be_delivery():
    assert cp.cheap_only([DELIVERY_REPORT, DELIVERY_GATE])
    assert not cp.cheap_only([DELIVERY_REPORT, SPACE])
    assert not cp.cheap_only([])


def test_a_ball_set_commit_beside_a_firmware_commit_has_both_tables_rebuilt_delivery_first(monkeypatch):
    """The lag's fit runs Balance, which reads the delivery."""
    ran = []
    monkeypatch.setattr(cp.subprocess, "run", lambda cmd: ran.append(cmd[-1]) or cp.subprocess.CompletedProcess(cmd, 0))
    judge = sequence((1, "\n".join((LAG_REPORT, DELIVERY_REPORT, DELIVERY_GATE))), (0, ""))
    assert cp.run(judge) == 0 and ran == ["host.session.delivery", "host.session.balllag"]


def test_a_stale_lag_alone_leaves_the_delivery_as_it_is(monkeypatch):
    ran = []
    monkeypatch.setattr(cp.subprocess, "run", lambda cmd: ran.append(cmd[-1]) or cp.subprocess.CompletedProcess(cmd, 0))
    assert cp.run(sequence((1, LAG_REPORT + "\n" + LAG_GATE), (0, ""))) == 0 and ran == ["host.session.balllag"]
