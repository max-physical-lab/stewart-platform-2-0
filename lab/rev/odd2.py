import odd as o; from odd import c, mk
for mm, sh in ((0, 0), (3, .05), (8, .05), (20, .05), (3, .1), (8, .1), (20, .1), (8, .2)): c.case(f"{100*sh:.0f} % of frames, at random, off {mm} mm", mk(mm, share=sh))
from sweep import noisy_at
for s in (0.45, 0.8, 1.0): c.case(f"frames' sigma {s} mm", noisy_at(s))
