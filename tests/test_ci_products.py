"""tools/ci_products.py (#123): only a stale delivery JSON is rebuilt in the CI checkout, then judged again; any other stale product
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
    assert cp.run(judge, lambda: rebuilt.append(1) or 0) == 0
    assert rebuilt == [1] and len(judge.calls) == 2


def test_a_stale_delivery_whose_rebuild_fails_is_a_failure():
    assert cp.run(sequence((1, DELIVERY_GATE)), lambda: 3) == 1


def test_a_delivery_still_stale_after_the_rebuild_is_a_failure_with_its_reason(capsys):
    assert cp.run(sequence((1, DELIVERY_GATE), (1, DELIVERY_GATE)), lambda: 0) == 1
    assert "delivery.json is stale" in capsys.readouterr().err


def test_an_expensive_stale_product_is_not_rebuilt_and_fails_with_its_reason(capsys):
    rebuilt = []
    assert cp.run(sequence((1, SPACE + "\n" + DELIVERY_GATE)), lambda: rebuilt.append(1) or 0) == 1
    assert rebuilt == [] and "npm run space" in capsys.readouterr().err


def test_a_crashed_judge_is_exit_2_and_never_a_rebuild():
    rebuilt = []
    assert cp.run(sequence((2, "Traceback (most recent call last):\n")), lambda: rebuilt.append(1) or 0) == 2
    assert rebuilt == []


def test_fresh_is_zero_with_no_rebuild():
    rebuilt = []
    assert cp.run(sequence((0, "")), lambda: rebuilt.append(1) or 0) == 0 and rebuilt == []


def test_cheap_only_needs_every_line_to_be_delivery():
    assert cp.cheap_only([DELIVERY_REPORT, DELIVERY_GATE])
    assert not cp.cheap_only([DELIVERY_REPORT, SPACE])
    assert not cp.cheap_only([])
