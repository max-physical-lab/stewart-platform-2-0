"""Every landing at pose 0 checked for a skipped belt tooth (ident/skipwatch.py), from felix, logged.

At rest, no fault, no run under way: held (on / stopped) within HOME_TOL of pose 0 (theta 16), or landed (off: released at
pose 0, the legs rest where they sag). One check per arrival, not per poll: again only after the state changed or a leg moved
past LEAVE. Held at pose 0 is where the baseline's stills were taken (widest margin); the sagged rest read 0.42 / −0.55° on
id2 / id5 with no skip (2026-11-28), within LIMIT by 0.05°.

A whole-tooth skip is set right (`--apply`) only when a second still agrees (the same legs, the same teeth): one bad frame
never moves a calibration. Anything else past LIMIT (a crank moved by no whole tooth: on its shaft) is logged for a person.

Disabled until P3.7 (U14): it polled and drove the retired legs daemon (04 P1.8). `due` and `same_skip` (pure) stay for P3.7.
"""

from __future__ import annotations

import numpy as np

from . import skipwatch as SW

HOME_TOL, LEAVE = 0.5, 2.0  # deg of theta: at pose 0; away from it
HELD = ("on", "stopped")
BUSY = ("arming", "running", "pausing", "paused")
DISABLED = ("ident.skiplanding: disabled until P3.7 (U14): it read and drove the retired legs daemon (04 P1.8); P3.7 folds the skip "
            "watch into the hub, and a zero is set only through calrun.zero.apply")


def due(st: dict, last: tuple[str, np.ndarray] | None) -> bool:
    """Check now? At rest: held at pose 0, or landed (released: the legs rest where they sag). Once per arrival: not again
    until the state changed or a leg moved more than LEAVE since `last` (the state and theta of the last check)."""
    th = np.asarray(st["theta"], float)
    if last is not None and st.get("state") == last[0] and np.abs(th - last[1]).max() <= LEAVE:
        return False
    if (st.get("run") or {}).get("phase") in BUSY or st.get("fault"):
        return False
    if st.get("state") == "off":  # released at pose 0 the legs sag below it; released anywhere else (θ80 stays up) is not a landing,
        return bool(th.max() < 16.0 + HOME_TOL)  # and the judge's FK did not converge there (2026-11-29, it killed the watcher)
    return st.get("state") in HELD and bool(np.abs(th - 16.0).max() < HOME_TOL)


def same_skip(a: SW.Judgement, b: SW.Judgement) -> bool:
    """Both stills see whole-tooth skips on the same legs, by the same teeth."""
    ka, kb = ([SW.teeth(j.e_deg[i]) for i in j.bad] for j in (a, b))
    return bool(a.bad) and a.bad == b.bad and ka == kb and all(ka)


def main() -> None:
    raise SystemExit(DISABLED)


if __name__ == "__main__":
    main()
