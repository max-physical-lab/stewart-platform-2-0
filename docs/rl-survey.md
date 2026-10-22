# Literature survey, 2026-10-23: the RL vs LQR precision gap

Tags:
- [R] = read the body.
- [A] = abstract only.
- [S] = search snippet only.
- [M] = from memory, unverified.

## Headline findings

1. **No credible precedent of RL beating a tuned LQR or MPC on ball-and-plate or ball balancing.**
   - A ball-and-plate actor-critic study reports RL less precise than PID, MPC, SMC and LQR [S].
   - Soft Stewart platform (IROS 2025, arXiv 2509.19525) [R]: SAC 6.38 cm vs NN-MPPI 1.98 cm, with no LQR comparison.
2. **Agyei et al., "Deep RL in Applied Control" (arXiv 2507.08196) [R]: RL loses to LQI on near-linear systems.**

   | System | LQI (ISE) | DRL (ISE) |
   |---|---|---|
   | TMS | 6.04 | 7.13–8.56 |
   | Crazyflie sim | 0.83 | 1.18–2.32 |

   RL wins only under saturation, integrator windup or non-minimum phase: under AUV windup, LQI oscillates without bound while DDPG and TD3 converge. RL's headroom is the saturation, delay and large-disturbance regime, not quiet balancing.
3. **Linear policy at the LQR gain, then zero-order or ES refinement:**
   - Theory:
     - Fazel 2018, arXiv 1801.05039 [A];
     - Qu, Yu, Low, Wierman, arXiv 2006.07476 [A];
     - arXiv 2303.08431 [R, partial]: the cost is strongly convex near K_lin, and zero-order PG converges linearly.
   - Practice:
     - Mania 2018, ARS, arXiv 1803.07055 [A]: linear policies match the then-SOTA on MuJoCo.
     - Gillen 2021, arXiv 2109.05604 [A]: deterministic-rollout random-search refinement.
     - Hirschowitz & Ramos 2025, TD-ES, arXiv 2511.09923 [R]: PPO→TD-ES 85.0 % IQM success vs PPO 67.2 %. Bounded triangular perturbations, σ 0.0125–0.03, deterministic rollouts.

## Ranked experiments (survey order) → master mapping

1. **Structured-gain ES** (K, pivot c, lead and filter; 10–60 params; CRN plus antithetic; deterministic eval; CMA-ES if ill-conditioned). → gain-K arm (claude/gain-k). Extend with CRN, a CMA-ES variant, and c plus the Q/R weights once K saturates.
2. **Certainty-equivalence re-identified LQR:** least-squares A, B from 100 Hz closed-loop sim data with delay augmentation, then re-solve Riccati. Tu & Recht, COLT 2019, arXiv 1812.03565 [S]. Gives a stronger baseline and a better residual start. Cheap.
3. **Hybrid BPTT: forward in true MuJoCo, backward through a simplified analytic ball-on-plate model** (state re-aligned each step, disturbances exogenous, SHAC H 32–64 with critic). Song, Kim, Scaramuzza, CoRL 2024, arXiv 2403.14864 [A]. No learned-WM exploitation. Don't differentiate through impacts: Suh 2022 arXiv 2202.00817; AHAC arXiv 2405.17784.
4. **Bounded-support ES refinement** of the best actor (TD-ES recipe above).
5. **Input-dependent baseline for residual PPO:** the critic sees the future disturbance schedule, plus a paired-rollout gradient-SNR diagnostic. Mao 2018, arXiv 1807.02264 [A]. Hypothesis: the residual's effect is far below the return variance from exogenous disturbances, so PG SNR is too low.
6. **Off-policy deterministic residual** (ResFiT TD3: bounded α, LayerNorm Q ensemble, UTD 2–8, base regulariser).
   - Ankile 2026, arXiv 2509.19301 [R]: ~200k steps vs ~40M for on-policy residual PPO on one task.
   - Policy Decorator 2025, arXiv 2412.13630 [R]: bounded residual α 0.03–0.1 is essential.
   - Caution: 2507.08196 shows TD3 and DDPG also lose to LQI near-linearly.
7. **Regret decomposition first** (quiet, push and impact; saturated vs not), then a gated residual u = u_LQR + w(x)·u_RL with w = 0 at small error.
   - Residual MPC, arXiv 2510.12717 [R, partial]: headroom came from the base's structural failure.
   - Song et al., Science Robotics 2023, arXiv 2310.10943 [A]: RL wins by optimising a better objective, not by optimising better.
8. **WM-exploitation fixes:**
   - SuperMimic recipe [R]: action noise 0.1, a fresh replay of ~1000 steps per env, Dyna starts, k = 8, H = 32, UTD 0.4, critic, no ensemble.
   - RWM-U, Li, Krause, Hutter, ICLR 2026, arXiv 2504.16680 [R]: a 5-member ensemble, r̃ = r − λ·u, λ = 1.
   - FD-Jacobian matching via mjd_transitionFD (no paper verified).
   - Select by true-sim return.
9. **Differentiable MPC as the policy class:**
   - Amos 2018, arXiv 1810.13400 [A];
   - Actor-Critic MPC, T-RO 2025, arXiv 2306.09852 [A];
   - DMPO, arXiv 2310.04590 [A]: 27 % over the best MPC on a real quadrotor.

   High cost. Mostly helps under constraints.
10. **PPO precision hygiene** (L1 or exp precision reward, lr→0, value normalisation): weak evidence, low prior.

## Don't

- More PPO steps, entropy or σ schedules (our 40M drift; TD-ES argues PG SNR collapses near competence).
- Expect a state-only-critic zero-init residual PPO to move. arXiv 2606.05236 [R]: residual PPO 162 mm vs base 3.7 mm after 50M, though with a different setup.
- Short-horizon BPTT without a critic (SuperMimic: fails at H ≤ 16).
- Differentiate through stiff contacts or impacts.
- Expect SAC or TD3 to be more precise.
- Full-network Gaussian ES with large σ.
- MBPO-style long model rollouts.
