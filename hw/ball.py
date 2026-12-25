"""Balls: the physical specs of the balls the machine takes; the MuJoCo body is plant/ballbody.py.

Every value but size and mass is ASSUMED until measured on the real plate
(docs/simulation.md lists the experiment for each):
- restitution e: ball dropped on the plate held at home, bounce height ratio
  = e². The contact is a linear spring-damper (MuJoCo solref in its direct
  form −k, −b, both per unit mass) at a fixed natural frequency CONTACT_W,
  with the damping ratio that rebounds at e: ζ = −ln e / √(π² + ln² e).
  Not solref's (timeconst, dampratio) form: its stiffness grows as 1/ζ², so a
  bouncy ball's contact rings faster than the 1e-4 s step can follow (a
  ping-pong ball gains energy on every bounce). On the servo-held plate the
  heavier golf ball rebounds a little lower (the plate gives); tests measure it.
- kinetic friction μ and tangential restitution e_x (the impact map, plant/impact.py: e_x = −(contact-point
  slip out)/(slip in) of a ball that grips): golf μ 0.18, e_x 0.1 (Cross, Am. J. Phys. 70, 1093 (2002):
  golf ball on polished granite, μ the mean of sliding bounces, e_x "about 0.1 when the ball grips");
  ping-pong μ 0.25, e_x 0 (the table law of Nakashima et al., JSME 2010, used by Conti et al.,
  arXiv:2606.28805 (2026): μ 0.25, grip to rolling). The plate is PMMA, not granite or a table: ASSUMED alike
  (hard, smooth). Static friction μ_s (MuJoCo's contact friction: the rolling ball's grip, ≥ μ): placeholder 0.4.
  MuJoCo has one coefficient, so a ball skidding in sustained contact (a flick) slides at μ_s, not μ. Rolling
  needs μ_s ≥ k/(1+k)·tan θ: 0.08 golf, 0.11 ping-pong at 15°; the balancer's jolts need more (at μ_s 0.18 golf
  micro-slips past multirate REST_S: 20× the fine steps, +6 % a Balance tick).
- rolling resistance (m: resisting torque = coefficient × normal force; `roll` while rolling, `roll_s` to start: plant/rolling.py) and
  torsional friction (m): coast-down and spin-down on the level plate.
- drag: ½ρ·Cd·A·|v|·v with Cd 0.47 (smooth sphere, Re 10³–10⁵); a ping-pong
  ball (2.7 g) loses ~12 % of its weight to drag at 3 m/s, a golf ball ~1 %;
  Magnus lift from its spin (plant/hit.py, hw/flight.py).
- contact time: Hertzian τ(v) on a rigid face (tau at tau_v): the contact
  spring of a fast impact is stiffened to it (plant/hit.py).
Inertia I = k·m·r² about any axis: k = 2/5 solid, 2/3 thin shell.
"""

from __future__ import annotations

import math
from dataclasses import dataclass

AIR = 1.2  # kg/m³
CONTACT_W = 2000.0  # rad/s: contact natural frequency (ω·dt = 0.2; contact lasts π/ω ≈ 1.6 ms)


@dataclass(frozen=True)
class Ball:
    name: str
    radius: float  # m
    mass: float  # kg
    k: float  # I = k·m·r²
    restitution: float
    mu: float = 0.4  # kinetic: the impact map's (plant/impact.py)
    ex: float = 0.0  # tangential restitution of a gripping impact (plant/impact.py)
    mu_s: float = 0.4  # static: MuJoCo's contact friction (rolling, resting)
    roll: float = 2e-5  # m; rolling resistance coefficient = roll / radius (kinetic: plant/rolling.py)
    roll_s: float = 0.0  # m; the resistance a ball that has lain breaks loose from (≥ roll; 0: roll, no breakaway)
    prompt: float = 1.0  # share of the way from `roll` to `roll_s` there after 0.1 s of rest; the other share grows with the time the ball lies
    give: float = (
        0.0  # m: how far it rolls until all of `roll` resists it, as a spring until then (plant/rolling.py); 0: at once
    )
    relief: float = (
        0.0  # not round: the slope it adds under itself as it turns, sd per axis (plant/rolling.py); 0: round
    )
    relief_len: float = 4e-3  # m: how far it rolls until that slope is another
    relief_seed: float = 0.0  # which one of the balls with this relief
    ease: float = 0.0  # LAB share of the relief's slope that is gone once the ball stays
    ease_s: float = 0.2  # LAB s
    seam: float = 0.0  # LAB steepest slope of the groove along a tennis ball's seam
    seam_w: float = 3e-3  # LAB m: from the groove's middle to there
    roll_fast: float = 0.0  # LAB m: `roll` of a ball that rolls fast (0: as `roll`)
    roll_v: float = 0.05  # LAB m/s: over which it goes there
    pits: float = 0.0  # LAB steepest slope of the pits and bumps on a part of the ball
    pits_w: float = 3.5e-3  # LAB m: from a pit's middle to there
    pits_share: float = 0.3  # LAB of the surface
    spin: float = 1e-4  # m
    cd: float = 0.47
    tau: float = 1.0e-3  # s: contact time on a rigid face at tau_v m/s (Hertzian ∝ v^-1/5; plant/hit.py)
    tau_v: float = 8.0
    contact_w: float = CONTACT_W  # rad/s: the contact spring at and below plant/hit.py V_SOFT, the floor above it

    @property
    def breakaway(self) -> float:
        """m: the rolling resistance a resting ball breaks loose from (`roll_s`, else `roll`)."""
        return max(self.roll_s, self.roll)

    @property
    def inertia(self) -> float:
        return self.k * self.mass * self.radius**2

    @property
    def radius_mm(self) -> float:
        return self.radius * 1e3  # the unit of the wire and the recordings (their key "radius" is in mm)


def shell_k(radius: float, wall: float) -> float:
    """k of a hollow sphere with a wall of the given thickness."""
    a = 1 - wall / radius
    return 2 / 5 * (1 - a**5) / (1 - a**3)


BALLS = {
    # ITTF: 40 mm, 2.7 g, 0.4 mm wall; bounces 23 cm from 30.5 cm on steel: e ≈ 0.87
    "pingpong": Ball("pingpong", 0.020, 0.0027, shell_k(0.020, 0.0004), 0.87, mu=0.25, ex=0.0, tau=1.0e-3, tau_v=8.0),
    # USGA: ≥ 42.67 mm, ≤ 45.93 g; core + cover taken as uniform; low-speed e on a hard plate
    # contact times ASSUMED (3417ee79^:catching/drop.py): golf 0.45 ms at 40 m/s, ping-pong 1.0 ms at 8 m/s
    "golf": Ball("golf", 0.042672 / 2, 0.04593, 2 / 5, 0.80, mu=0.18, ex=0.1, tau=0.45e-3, tau_v=40.0),
    # ITF Rules of Tennis, Appendix I (type 2): 56.0–59.4 g, 6.54–6.86 cm, dropped 254 cm onto concrete rebounds
    # 135–147 cm (e 0.73–0.76): the middles. I = 0.55·m·r² (Brody, Cross, Lindsey 2002, The Physics and Technology of
    # Tennis). ASSUMED until measured (docs/bringup.md §5): μ 0.5 and e_x 0 on the PMMA plate (felt that grips: Cross,
    # Am. J. Phys. 70, 482 (2002), a tennis ball's horizontal restitution ≈ 0 when it grips); μ_s 0.6; Cd 0.55 (Mehta &
    # Pallis 2001, Sports Eng. 4, 177: fuzzy ball, Re 10⁵); contact ~5 ms on a rigid face (Cross 1999, Sports Eng. 2,
    # 23) and soft below that: its own spring, not CONTACT_W, at low speed (contact_w 400 rad/s ≈ π/τ(1 m/s)); rolling C_rr ~0.02.
    # From the REAL ball's paths and rests on 34 tapes of 12-24 and 12-25 (docs/simulation.md): roll 6e-4 m = 1.0°, roll_s 9.8e-4 m = 1.7° (what holds
    # it at more than that is its own unevenness), give 1.0 mm, relief 0.028 = 1.6° over 4.2 mm.
    "tennis": Ball(
        "tennis",
        0.0335,
        0.0577,
        0.55,
        0.75,
        mu=0.5,
        ex=0.0,
        mu_s=0.6,
        roll=6e-4,
        roll_s=9.8e-4,
        give=1.0e-3,
        relief=0.028,
        relief_len=4.2e-3,
        cd=0.55,
        tau=5.0e-3,
        tau_v=10.0,
        contact_w=400.0,
    ),
}
BENCH = "tennis"  # the ball on the bench (#781, #816): the one default of the hubs, ident and the replays


def damping_ratio(e: float) -> float:
    """Damping ratio of a linear spring-damper that rebounds with restitution e."""
    if not 0 < e < 1:
        raise ValueError(f"restitution {e}: need 0 < e < 1")
    return -math.log(e) / math.sqrt(math.pi**2 + math.log(e) ** 2)
