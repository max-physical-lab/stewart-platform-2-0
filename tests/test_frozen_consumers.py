"""04 P1.8 (00-R19, 10-C5): the legs daemon's consumers are disabled, not ported; each entry says why and until when (U14)."""

import sys

import pytest

from ident import boardrun, skiplanding, skipwatch


@pytest.mark.parametrize(("main", "argv", "step"), [(boardrun.main, ["go", "--name", "plate1"], "P3.6"),
                                                    (skipwatch.main, ["check", "B.json", "--apply"], "P3.7"),
                                                    (skiplanding.main, ["B.json", "--apply"], "P3.7")])
def test_frozen_consumers_say_why(monkeypatch, main, argv, step):
    monkeypatch.setattr(sys, "argv", ["x", *argv])
    with pytest.raises(SystemExit) as e:
        main()
    assert "U14" in str(e.value) and f"until {step}" in str(e.value) and "legs daemon" in str(e.value)


def test_no_consumer_reaches_the_legs_daemon():
    import vision.camd as camd
    for m in (boardrun, skipwatch, skiplanding, camd):
        src = open(m.__file__ or "").read()
        assert ":8740" not in src and "ctl/status.txt" not in src and "legs_status" not in src, m.__name__
