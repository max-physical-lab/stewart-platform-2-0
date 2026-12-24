//! Host silences of 0.1 to 5 s at any moment of a balance, a path at the cone's edge and a push, with and without a cone. SIL_N flights a case.
#![allow(clippy::all)]
use sp2_core::engine::tube::ball_dist;
use sp2_core::wire::BoardState;
mod common;
use common::cone_bench::{Bench, P, Tape, spacings};
struct R(u64);
impl R { fn u(&mut self) -> f64 { self.0 ^= self.0 << 13; self.0 ^= self.0 >> 7; self.0 ^= self.0 << 17; (self.0 >> 11) as f64 / (1u64 << 53) as f64 } fn r(&mut self, a: f64, b: f64) -> f64 { a + (b - a) * self.u() } }
#[test]
fn silences() {
    let n: usize = std::env::var("SIL_N").map_or(4, |s| s.parse().unwrap());
    let tape = Tape::load();
    let cap = tape.region();
    let _ = cap;
    let a = tape.stream("a");
    println!("{:<8} {:<7} {:<28} {:>3} trips {:>8} {:>8} {:>8} {:>9} {:>9} {:>8} {:>7} {:>6}", "stream", "cone", "ticks", "n", "peak", "exits", "short", "stop_ms", "moved_mm", "offcone", "late_mm", "lost");
    for kind in ["balance", "path", "push"] { for cone in [true, false] { for (name, _, spacing) in spacings() {
        let mut rng = R(0x9E37_79B9_7F4A_7C15 ^ (name.len() as u64) << 7 ^ kind.len() as u64);
        let (mut trips, mut peak, mut exits, mut short, mut stop, mut moved, mut off, mut late, mut lost) = (0, 0.0f64, 0, 0, 0.0f64, 0.0f64, 0.0f64, 0.0f64, 0);
        for f in 0..n {
            let (w, ph, edge) = (rng.r(1.5, 5.0), rng.r(0.0, 6.28), rng.r(4.0, 9.0));
            let push_t = rng.r(1.0, 3.0);
            let dir = rng.r(0.0, 6.28);
            let at = |t: f64| -> P { match kind {
                "balance" => { let i = a.partition_point(|s| s.0 <= t).max(1) - 1; a[i.min(a.len() - 1)].1 }
                "path" => { let e = edge * (t / 0.8).min(1.0); tape.tilted(e * (w * t + ph).cos(), e * (w * t + ph).sin()) }
                _ => { let e = if t < push_t { 0.5 } else { 12.0 * (-(t - push_t) * 3.0).exp() * ((t - push_t) * 7.0).cos() }; tape.tilted(e * dir.cos(), e * dir.sin()) } } };
            let quiet0 = if kind == "push" { push_t + rng.r(-0.05, 0.6) } else { rng.r(0.5, 3.5) };
            let quiet = if f % 3 == 0 { rng.r(0.1, 0.4) } else { rng.r(0.4, 5.0) };
            let end = quiet0 + quiet + 2.0;
            let mut b = Bench::at(tape.ik, &at(0.0));
            b.say(cone.then(|| tape.region()));
            let (t0, mut next, mut k, mut still, mut last) = (b.t, 0.0, 0usize, 0.0, b.eng.setpoint);
            let mut before = None;
            let ttl = 0.1;
            loop {
                let t = b.t - t0;
                if t > end { break; }
                if t >= next && !(t >= quiet0 && t < quiet0 + quiet) {
                    // the ball test's clock goes on under the silence, as the host's does
                    if !b.eng.apply_cmd(sp2_core::engine::EngineCmd::SetPoseTarget { pose: at(t), expires_at: b.t + ttl }) { lost += 1; }
                    next = t + 0.0085;
                }
                k += 1;
                let dt = spacing(k);
                let out = b.tick_with_(dt);
                if out.tripped.is_some() { trips += 1; break; }
                let p = b.eng.setpoint;
                if t > quiet0 + ttl + 0.009 && t < quiet0 + quiet {
                    if before.is_none() { before = Some(p); }
                    if ball_dist(&p, &last) > 1e-4 { still = t - (quiet0 + ttl); }
                    moved = moved.max(ball_dist(&p, &before.unwrap()));
                }
                if cone { off = off.max(tape.off_cone(&p)); }
                if t > quiet0 + quiet + 1.0 && kind != "push" { late = late.max(ball_dist(&p, &at(t - 0.02))); }
                last = p;
                if t + dt > end { exits += out.tube_exits; short += out.crank_shortfalls; }
            }
            stop = stop.max(still);
            peak = peak.max(b.peak);
        }
        println!("{:<8} {:<7} {:<28} {:>3} {:>5} {:>8.0} {:>8} {:>8} {:>9.0} {:>9.1} {:>9.3} {:>8.2} {:>6}", kind, cone, name, n, trips, peak, exits, short, 1e3 * stop, moved, off, late, lost);
    }}}
}
