"""camd runs at the priority it is started with (nice 0), not below it. It had os.nice(10) since 11-28 ("below the host", when it detected 10 frames
a second for a leg daemon); at 118 fps for the ball it feeds the balance loop, and at nice 10 on felix it queued behind jobdesk's background builds
(12-13: pid at nice 10 while its parent was 0). A camera loop that the machine's batch work can starve is the REAL bench's problem, not a courtesy."""

from pathlib import Path

CAMD = Path(__file__).resolve().parent.parent / "vision/camd.py"


def test_camd_does_not_lower_its_own_priority():
    assert "os.nice(" not in CAMD.read_text()
