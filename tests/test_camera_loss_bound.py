"""How long a ball trial goes on without its camera: the timers between camd's last line and the trial's end, each in a file of its own, added up. The
balance law steers on its estimate alone in that time."""

from host.served.reallive import WATCH_HZ
from host.served.realsensor import STALE_S
from host.served.rtrun import SYNC_HZ
from host.session.modes import LOST
from vision.camd_uds import HB_S
from vision.remote import DEAD_AFTER_S

PASSES_S = 0.1  # s: what the passes of the tick and of the watchdog may add to it


def test_a_silent_camera_ends_its_trial_within_the_life_of_the_estimate():
    """The client's timeout, one pass of the tick that reads it and one of the watchdog that ends the trial. After LOST the estimate has no ball."""
    assert DEAD_AFTER_S + 1 / SYNC_HZ + 1 / WATCH_HZ <= LOST + PASSES_S


def test_a_camera_whose_frames_stopped_starts_no_trial_and_a_heartbeat_can_be_late_once():
    assert STALE_S <= DEAD_AFTER_S, "a start is refused no later than the camera counts as gone"
    assert 2 * HB_S < DEAD_AFTER_S, "one heartbeat lost is not a dead camd"
