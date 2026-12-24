# Review of the balance's host side (draft: the full-simulator counts are still running)

Reviewed: `fix-tubelag` at d3cb71e, the Python that feeds the path (`control/pointplan.py`, `control/balancer.py`, `control/estimator.py`,
`host/session/modes.py`). The known fault (the 5 % share of `plan()`) is taken out in the bench only: both axes get 1/√2 of every limit ("fair").

## First result: the fair share is not enough

A way starts from the tilt the plate has (plus the filter's bias) and may unwind it only at 0.4 of the tilt rate, and nothing looks at how far
out it goes. By direct call of the fair `plan()` (tennis, `review-scripts/wayreach.py`), target the middle:

| start | the way's farthest point |
|---|---|
| ball in the middle at rest, tilt + bias 600 mm/s² (5.5°) | 82 mm |
| the same, 800 mm/s² (7.4°) | 193 mm |
| the same, 1000 mm/s² (9.2°) | 378 mm |
| ball in the middle, level plate, rolling at 250 mm/s | 102 mm |
| the same at 300 mm/s | 135 mm |

The edge is at 125 mm. The law's own feedback stops the same balls well inside (counts follow).
