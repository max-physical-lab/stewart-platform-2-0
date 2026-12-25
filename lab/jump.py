"""LAB. The camera's answer jumps, as on REAL (b1225i, 38 000 frames): at some places a frame reads the ball 0.3 to 1 mm aside, the next one does not. Drawn by the place: a cell of
CELL mm has a way it errs, how far and how often; more cells do so on the +x side and near the edge."""
import numpy as np

CELL, MM_A_PX = 12.0, 0.33


def aside(pos, rng, seed: int = 7) -> np.ndarray:
    """px the frame errs by, for a ball at `pos` (mm, plate)."""
    h = np.random.default_rng([seed, *(int(v) for v in np.floor((np.asarray(pos[:2]) + 1200.0) / CELL))])
    r = float(np.hypot(*pos[:2]))
    often = 0.75 if pos[0] > 25 else 0.45 if r > 50 else 0.2
    own, p, size, a = h.random(), h.uniform(0.05, 0.5), h.uniform(0.35, 1.0), h.uniform(0, 2 * np.pi)
    if own > often or rng.random() > p:
        return np.zeros(2)
    return size / MM_A_PX * np.array([np.cos(a), np.sin(a)])
