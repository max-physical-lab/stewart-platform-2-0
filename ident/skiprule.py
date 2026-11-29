"""The skip rule (06 P3.7a): one judgement per still, and a decision from two still: a skip is applied only when two trusted stills agree on
the same whole teeth, and nothing moved between them. Pure numpy: no balance import (the hub reads this, and the monitor's worker judges).

Moved here from ident/skipwatch.py (teeth, correction, verdict, the constants) and the retired landing checker (same_skip); their old
homes are gone (P3.7b). A crank that is off by something that is not a whole tooth is MOVED: a person decides, never the rule.
"""

from __future__ import annotations

from dataclasses import dataclass

import numpy as np

from host.rezero import STILL  # a leg that moved more than this between the stills is not at rest: no skip is applied from it

TOOTH = (1.125, 4.5)  # deg of crank: one tooth of belt stage 1, of stage 2
LIMIT = 0.6  # deg: a crank moved against its motor (one still's worst on the baseline recordings: 0.53°)
TRUST_PX = 2.0  # a still whose rms is above this is not judged (the board moved on the plate, glare, a hand in view)
SIGMA_STILL = 0.16  # deg: one still's per-leg crank-angle sd on the 38-still baseline (the upper end of 0.11–0.16°)
SIGMA_SOURCE = "ident/skipwatch.py docstring: one still's error sd 0.11–0.16° per leg on the 38-still baseline (2026-11-28); upper end"
SIGMA_REDERIVE = "re-measure the per-leg sd and re-pin TOL after P3.10 (the calibrated camera changes the still accuracy): ledger"
TOOTH_CAP = 0.4  # × a tooth: a residual nearer than this to k teeth counts as k teeth, so the tooth count stays unambiguous


def tolerance(sigma_deg: float) -> float:
    """How far (deg) a residual may sit from a whole number of teeth and still count as that many: 3·σ_still (the noise of one still, three
    sd), capped at TOOTH_CAP teeth. Derived, not tuned: the cap binds from σ ≥ 0.15°."""
    return min(3.0 * sigma_deg, TOOTH_CAP * TOOTH[0])


TOL = tolerance(SIGMA_STILL)  # 0.45°: the id4 case (22.11°, 0.39° off 20 teeth) is inside


def chance_of_tooth(tol: float = TOL) -> float:
    """The chance that a random residual lands within `tol` of a whole tooth: 2·tol/tooth (0.80 at TOL). The evidence a proposal carries:
    at today's accuracy the whole-tooth test is weak evidence, and the person who signs sees how weak."""
    return min(1.0, 2.0 * tol / TOOTH[0])


def teeth(e_deg: float) -> int:
    """Whole stage-1 teeth in a crank's error (0: none, or not a whole number of them)."""
    k = round(e_deg / TOOTH[0])
    return k if abs(e_deg) >= LIMIT and abs(e_deg - k * TOOTH[0]) < TOL else 0


def correction(e_deg: float) -> float:
    """What recovery sets right: a skip is whole teeth exactly (the calibration comes back, not the camera's read of it)."""
    k = teeth(e_deg)
    return k * TOOTH[0] if k else (e_deg if abs(e_deg) >= LIMIT else 0.0)


def verdict(e_deg: float) -> str:
    if abs(e_deg) < LIMIT:
        return "ok"
    k = teeth(e_deg)
    if k:
        st2 = f" or {k // 4:+d} stage-2" if k % 4 == 0 else ""
        return f"SKIPPED {k:+d} stage-1 tooth{st2}"
    return "MOVED (not a whole tooth: the crank on its shaft?)"


@dataclass
class Judgement:
    """One still judged: the state of the machine and the crank errors (true − read, host deg), the still's rms, and the legs past LIMIT."""

    state: str
    theta: list[float]  # legsd's, the still's mean
    e_deg: list[float]  # each crank's error (true − read), host degrees
    rms_px: float
    corners: int
    bad: list[int]  # legs past LIMIT (empty when rms_px > TRUST_PX: not judged)
    q_rad: list[float]  # the crank angles the host read at the still (rad): the stills' movement is measured on these
    mono: float  # when the still was taken (monotonic s)

    @property
    def trusted(self) -> bool:
        return self.rms_px <= TRUST_PX


def same_skip(a: Judgement, b: Judgement) -> bool:
    """Both stills see whole-tooth skips on the same legs, by the same teeth."""
    ka, kb = ([teeth(j.e_deg[i]) for i in j.bad] for j in (a, b))
    return bool(a.bad) and a.bad == b.bad and ka == kb and all(ka)


@dataclass(frozen=True)
class Decision:
    action: str  # apply | flagged | global_error | ok | untrusted | no_still
    reason: str
    legs: tuple[int, ...] = ()  # the legs the decision is about


def decide(j1: Judgement | None, j2: Judgement | None) -> Decision:
    """What two stills say. `apply` only when both are trusted, the same whole teeth are on the same legs, and no leg moved between them by
    STILL or more. Anything else that is out of LIMIT is `flagged`: a person decides (a MOVED leg is never corrected by the rule)."""
    if j1 is None or j2 is None:
        return Decision("no_still", "a single still never applies: the second one must agree")
    if not (j1.trusted and j2.trusted):
        return Decision("untrusted", f"rms {max(j1.rms_px, j2.rms_px):.2f} px > {TRUST_PX:g}: not judged")
    if not j1.bad and not j2.bad:
        return Decision("ok", "every crank within LIMIT")
    if all(abs(x) > TOL for x in j1.e_deg) and all(abs(x) > TOL for x in j2.e_deg):
        return Decision("global_error", f"all six cranks off by more than {TOL:.2f}°: a common mode (camera, board or frame pose), not a belt; "
                        "logged, never proposed", tuple(range(6)))
    moved = float(np.abs(np.asarray(j2.q_rad) - np.asarray(j1.q_rad)).max())
    if not same_skip(j1, j2):
        return Decision("flagged", "the stills do not agree on whole teeth on the same legs", tuple(j1.bad or j2.bad))
    if moved >= STILL:
        return Decision("flagged", f"a leg moved {moved:.3f} rad between the stills (STILL {STILL:.3f}): not at rest", tuple(j1.bad))
    return Decision("apply", "two trusted stills agree on whole teeth, and nothing moved", tuple(j1.bad))
