"""run i, the hand push at 6.6 s: the host's own Balance fed the tape's detections, with and without the 9 that sit on the hand.

    PYTHONPATH=. uv run python bench/results/2026-12-12-balance-first/ab_hand.py

Open loop (the recorded plate pose stays the input): it shows what the law commands from the same data, not where the ball
would then have gone. The rows "with" must reproduce the recorded command, or the replay says nothing.

A record of that day: they do on commit 32a23c04b (0.015 deg rms), under the law the run had. Run it there; under a
later law it stops or says nothing.
"""

from pathlib import Path

import numpy as np

from bench import ballrun
from core.rig import rig_of
from control.balancer import Balancer, ControlSpec
from host.machine.balllag import ball_lag
from host.rules.applied import Applied
from host.session.modes import Balance
from host.tapes import tape
from hw.camera import Camera, Frame
from kin.crank import pose_rotation

HERE = Path(__file__).parent


def main() -> None:
    run, doc = ballrun.RunLog.read_tape(HERE / "s2-1212-i.tape.jsonl.gz")
    rig = rig_of()
    applied = Applied.load(HERE / "calibration.json")
    cam, ball = applied.camera(Camera(rig)), ballrun.BALLS["tennis"]
    radius, center = ball.radius * 1000, np.asarray(rig["platform"]["center"], float)
    keep = ballrun.ball_frames(run, float(tape.run_meta(doc.header)["camera"]["tau_s"]))
    t0 = float(run.frame_truth_t[keep][0])
    times, sent = run.tick_t, run.setpoint
    frames = sorted(
        (
            Frame(float(run.frame_truth_t[i]), float(run.frame_t[i]), np.asarray(run.frame_px[i][0]), np.zeros(3))
            for i in keep
            if run.frame_px[i] is not None
        ),
        key=lambda f: f.ready,
    )

    class Host:
        setpoint = sent[0]

        def belief(self, t: float) -> tuple[np.ndarray, np.ndarray]:
            pose = sent[min(int(np.searchsorted(times, t)), len(times) - 1)]
            return pose_rotation(*pose[3:]), center + pose[:3]

    host = Host()
    on_hand = [
        f
        for f in frames
        if 6.55 <= f.t - t0 <= 6.72 and f.px is not None and cam.backproject(f.px, *host.belief(f.t), radius)[0] < -40
    ]

    def replay(dropped: list[Frame]) -> np.ndarray:
        pivot = np.array([0.0, 0.0, cam.plate_top + (1 + ball.k) * radius])
        law = Balancer(
            ball.k, pivot, 12.0, ControlSpec(), lag=ball_lag("tennis")
        )  # (12.0: the tilt cap these runs had, ControlSpec.tilt_max then)
        mode = Balance(
            law, ball.k, radius, cam, lag=law.lag, log=False
        )  # (this calibration has no measured camera noise: the default filter, as on the run)
        skip, out, j = {id(f) for f in dropped}, np.zeros((len(times), 6)), 0
        for i in range(1, len(times)):
            host.setpoint = sent[i - 1]
            while j < len(frames) and frames[j].ready <= times[i]:
                if id(frames[j]) not in skip:
                    mode.frame(frames[j], host)
                j += 1
            out[i] = mode.pose(float(times[i]), host)
        return out

    with_hand, without = replay([]), replay(on_hand)
    rel = times - t0
    before = (rel >= 2.5) & (rel < 6.5)
    print(f"detections on the hand: {len(on_hand)} ({on_hand[0].t - t0:.3f}..{on_hand[-1].t - t0:.3f} s)")
    print(
        f"replayed minus recorded command, 2.5..6.5 s: rms {np.sqrt(((with_hand - sent)[before, 3:5] ** 2).mean()):.3f} deg"
    )
    print("    t  pitch (deg): recorded  with the hand  without")
    for when in (6.55, 6.65, 6.75, 6.85, 6.95, 7.05, 7.15, 7.25, 7.35):
        i = int(np.searchsorted(rel, when))
        print(f"{when:5.2f}              {sent[i, 4]:+8.1f}  {with_hand[i, 4]:+13.1f}  {without[i, 4]:+7.1f}")


if __name__ == "__main__":
    main()
