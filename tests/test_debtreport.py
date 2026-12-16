"""tools/debtreport.py (#1028): an issue's area and source, the 24 h tally, and the net-line table."""

from datetime import UTC, datetime

from tools import debtreport as dr

SELECTED_BY = ("tools/debtreport.py",)
NOW = datetime(2026, 12, 14, 12, 0, tzinfo=UTC)


def issue(created, closed, labels, body="", state="OPEN"):
    return {
        "createdAt": created,
        "closedAt": closed,
        "state": state,
        "body": body,
        "labels": {"nodes": [{"name": n} for n in labels]},
    }


def test_area_is_the_label_else_the_first_path_and_source_skips_severity_and_area():
    assert dr.classify(issue("", None, ["severity:mid", "area:tests", "test-health"])) == ("tests", "test-health")
    assert dr.classify(issue("", None, ["severity:low"], "broken in `host/safety/powerview.py` and tests/x.py")) == (
        "host",
        "(no source)",
    )
    assert dr.classify(issue("", None, [])) == ("(no path)", "(no source)")


def test_tally_counts_opened_and_closed_inside_the_window_only():
    since = datetime(2026, 12, 13, 12, 0, tzinfo=UTC)
    issues = [
        issue("2026-12-14T01:00:00+00:00", None, ["area:host", "audit-1"]),
        issue("2026-12-10T01:00:00+00:00", "2026-12-14T02:00:00+00:00", ["area:host", "audit-1"], state="CLOSED"),
        issue("2026-12-01T01:00:00+00:00", "2026-12-02T02:00:00+00:00", ["area:host", "audit-1"], state="CLOSED"),
    ]
    opened, closed, open_now = dr.tally(issues, since)
    assert (opened[("host", "audit-1")], closed[("host", "audit-1")], open_now) == (1, 1, 1)


def test_render_lists_zone_net_lines_and_the_total():
    text = dr.render(24, dr.Counter(), dr.Counter(), 3, {"host": (10, 4), "tests": (5, 9)})
    assert "host" in text and "+6" in text and "-4" in text and "total" in text and "+2" in text
