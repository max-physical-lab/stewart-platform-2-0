"""The ray constants (design/evaluate.mjs S_MAX, STEP; design/method/rays.mjs
TOL): a ray walks s in STEP up to S_MAX, then `refine` bisections; an IK root
is found to TOL in s."""

S_MAX, STEP = 1.5, 0.1
TOL = 1e-6
