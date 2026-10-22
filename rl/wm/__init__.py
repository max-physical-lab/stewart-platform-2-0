"""A learned differentiable world model of the Balance env and first-order policy learning through it (BPTT, a
short-horizon actor–critic): SuperMimic's recipe (Liao et al. 2026, arXiv 2610.28480; SHAC: Xu et al. 2022) on our
env. docs/rl.md, the world-model experiment; gates G1 (prediction), G2 (BPTT from zero), G3 (paired vs LQR_native)."""
