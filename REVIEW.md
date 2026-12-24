# Review of the balance's host side (draft 2: the full-simulator counts are still running)

Reviewed: `fix-tubelag` at d3cb71e, the Python that feeds the path (`control/pointplan.py`, `control/balancer.py`, `control/estimator.py`,
`host/session/modes.py`). The known fault (the 5 % share of `plan()`, issue 1911) is taken out in the bench only: both axes get 1/√2 of every
limit ("fair"), or the way is the straight line issue 1911 names ("line").

## For whoever fixes `plan()`: neither the fair share nor the straight line is enough

A way starts from the acceleration the ball has (tilt + the filter's bias, `control/balancer.py` `_way`) and may unwind it only at 0.4 of the
tilt rate. Nothing looks at where the way goes. By direct call (`review-scripts/wayreach.py`, tennis):

| start, target the middle | fair: farthest point | line: past the middle |
|---|---|---|
| REAL trial n, 27.89 s (issue 1911; the branch's own: 2708 mm, 66.8 s) | 73 mm (the start) | 0 mm |
| at rest 60 mm out, 800 mm/s² (7.4°) toward the middle | – | 37 mm |
| at rest 60 mm out, 1000 mm/s² (9.2°) toward the middle | – | 129 mm |
| at rest in the middle, 800 mm/s² | 193 mm | – |
| at rest in the middle, 1000 mm/s² | 378 mm | – |
| in the middle, level, rolling at 300 mm/s | 135 mm | – |

In the loop (the light plant of `review-scripts/lite.py`, full-simulator counts follow): a push of 300 mm/s, and the target set again 0.4 s later,
while the plate leans back to stop the ball: line 3 of 3 over the edge, fair 3 of 3; the same push with no new target: 0 of 3 (it stops at 76 mm).
The one change that removes it in both: a way that goes more than 10 mm from the segment between ball and target is not walked (the law then
steps, as it does where `plan()` finds none): 0 of 3.
