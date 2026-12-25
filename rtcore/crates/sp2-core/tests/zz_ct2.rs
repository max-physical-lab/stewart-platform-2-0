//! Research only (read-ct2): what the plate does when a balance leaves its cone, on two REAL balance streams.
#![allow(clippy::unwrap_used)]
use sp2_core::engine::modes::ControlMode;
use sp2_core::engine::tube::{CT2, Tube, ball_dist, dist_to_segment};
use sp2_core::engine::{EngineCmd, TiltRegion};
use sp2_core::kin::ZERO_POSE;
use sp2_core::wire::BoardState;
mod common;
use common::cone_bench::{Bench, P, Tape, spacings};

const LEAD: f64 = 0.4;
const AFTER: f64 = 1.6;
const BALL: f64 = 9810.0 / 1.6; // mm/s^2 a radian of tilt gives a tennis ball

#[derive(Clone, Copy, Debug, PartialEq)]
enum What { Nothing, NudgeUnderLaw, NudgeWhileLevelling, WordEnds, AnotherCone, WordEndsAndStands, JumpsNudge, JumpsWordEnds }
#[derive(Clone, Copy, Debug)]
enum Then { GoOn, Stop(f64), Silent(f64) }

#[derive(Default, Clone, Copy)]
struct Row { held: f64, speed: f64, outs: f64, age: f64, off: f64, cone: f64, ball: f64, lag: f64, exits: f64, false_exits: f64, rest: f64, trips: f64, stood: f64, over: f64 }

struct Rng(u64);
impl Rng { fn n(&mut self) -> f64 { self.0 = self.0.wrapping_add(0x9E37_79B9_7F4A_7C15); let mut z = self.0; z = (z ^ (z >> 30)).wrapping_mul(0xBF58_476D_1CE4_E5B9); z = (z ^ (z >> 27)).wrapping_mul(0x94D0_49BB_1331_11EB); ((z ^ (z >> 31)) >> 11) as f64 / (1u64 << 53) as f64 } }

fn run(tape: &Tape, stream: &[(f64, P)], tx: f64, what: What, then: Then, spacing: fn(usize) -> f64, seed: u64) -> Row {
    CT2.with(|v| v.borrow_mut().clear());
    let mut r = Rng(seed);
    let region = tape.region();
    let mut cone = Tube::new();
    cone.enter(&ZERO_POSE, Some(region));
    let jumps = matches!(what, What::JumpsNudge | What::JumpsWordEnds);
    let nudged = matches!(what, What::NudgeUnderLaw | What::NudgeWhileLevelling | What::JumpsNudge);
    let law = |t: f64| { let k = stream.partition_point(|s| s.0 <= t).clamp(1, stream.len()) - 1; (stream[k].1[3], stream[k].1[4]) };
    let t0 = tx - LEAD;
    let first = law(t0);
    let mut b = Bench::at(tape.ik, &tape.tilted(first.0, first.1));
    b.say(Some(region));
    let began = b.t;
    let mut row = Row::default();
    let (mut sent_k, mut left, mut k, mut over_since) = (-1.0, false, 0usize, None);
    let mut told: Vec<P> = vec![tape.tilted(first.0, first.1)];
    let (mut a, mut x1) = (first, first);
    let (mut jump, mut next_jump) = (first, 0.0);
    let (mut v, mut d) = ((0.0, 0.0), (0.0, 0.0));
    let mut stand = None;
    let mut stopped = None;
    let mut exits0 = 0;
    let mut law_tilt = first;
    let (mut now_target, mut still) = (told[0], 0.0);
    while b.t - began < LEAD + AFTER {
        let t = t0 + (b.t - began);
        let since = t - tx;
        if since >= 0.0 && !left {
            left = true;
            match what { What::WordEnds | What::WordEndsAndStands | What::JumpsWordEnds => b.say(None), What::AnotherCone => b.say(TiltRegion::new([0.0, 0.0, 32.5], [0.0, 0.0, 72.87], 23.61)), _ => {} }
            if what == What::WordEndsAndStands { stand = Some(b.eng.setpoint); }
            row.age = 0.0; row.exits = 0.0;
        }
        let silent = matches!(then, Then::Silent(s) if since >= s && since < s + 0.6);
        if let Then::Stop(s) = then && since >= s && stopped.is_none() { b.eng.apply_cmd(EngineCmd::Stop); stopped = Some(b.t); }
        if (t * 120.0).floor() > sent_k && !silent && stopped.is_none() {
            sent_k = (t * 120.0).floor();
            let h = 1.0 / 120.0;
            law_tilt = if jumps {
                if t >= next_jump { next_jump = t + 0.02 + 0.2 * r.n(); let (l, w) = (tape.cap_deg * r.n().sqrt() * 0.999, r.n() * std::f64::consts::TAU); let p = tape.leaned(l, w / std::f64::consts::TAU); jump = (p[3], p[4]); }
                jump
            } else if what == What::NudgeWhileLevelling && since >= 0.0 {
                // the law with no ball (control/balancer.py): its two stages at 31.5 rad/s, back to level at 10 deg/s
                let w = 31.5 * h;
                let clip = |p: (f64, f64), c: f64| { let n = p.0.hypot(p.1); if n <= c { p } else { (p.0 * c / n, p.1 * c / n) } };
                let s = clip((-w * x1.0, -w * x1.1), 10.0 * h); x1 = (x1.0 + s.0, x1.1 + s.1);
                a = (a.0 + w * (x1.0 - a.0), a.1 + w * (x1.1 - a.1));
                a
            } else { let was = law_tilt; let now = law(t); x1 = (now.0 + (now.0 - was.0) / h / 31.5, now.1 + (now.1 - was.1) / h / 31.5); a = now; now };
            let mut p = tape.tilted(law_tilt.0, law_tilt.1);
            if let Some(at) = stand { p = at; law_tilt = (at[3], at[4]); }
            if nudged && (0.0..1.0).contains(&since) { p[0] += 6.0 * 64.0 * (since * (1.0 - since)).powi(3); }
            now_target = p; told.push(p);
            b.eng.apply_cmd(EngineCmd::SetPoseTarget { pose: p, expires_at: b.t + 0.05 });
        }
        let dt = spacing(k); k += 1;
        let was = b.eng.setpoint;
        let out = b.tick_with(dt, BoardState::On, |_| ());
        if let Some(why) = &out.tripped { row.trips = 1.0; println!("TRIP {what:?} {then:?} seed {seed} tx {tx:.2} at {:.1} ms after the exit, {:.2} mm off the cone: {why:?}", since * 1e3, region.dist(&cone.coords(&b.eng.setpoint))); break; }
        if since < 0.0 { exits0 = out.tube_exits; continue; }
        let x = b.eng.setpoint;
        let in_cone = region.dist(&cone.coords(&x));
        row.cone = row.cone.max(in_cone);
        let new_exits = (out.tube_exits - exits0) as f64;
        if new_exits > row.exits { let off = told.windows(2).rev().take(240).map(|w| dist_to_segment(&x, &w[0], &w[1])).fold(in_cone, f64::min); if off <= 1.5 { row.false_exits += new_exits - row.exits; } }
        row.exits = new_exits;
        row.off = row.off.max(told.windows(2).rev().take(240).map(|w| dist_to_segment(&x, &w[0], &w[1])).fold(in_cone, f64::min));
        if out.aim_age_s.is_finite() { row.age = row.age.max(out.aim_age_s); if out.aim_age_s > 0.03 { over_since.get_or_insert(b.t); } else if let Some(s) = over_since.take() { row.over = f64::max(row.over, b.t - s); } }
        if ball_dist(&was, &x) / dt < 5.0 { still += dt; row.stood = f64::max(row.stood, still); } else { still = 0.0; }
        if stopped.is_none() && !silent {
            row.lag = row.lag.max(ball_dist(&x, &now_target));
            for (e, (vv, dd)) in [(x[3] - law_tilt.0, (&mut v.0, &mut d.0)), (x[4] - law_tilt.1, (&mut v.1, &mut d.1))] { *vv += BALL * e.to_radians() * dt; *dd += *vv * dt; }
            if since < 1.0 { row.ball = row.ball.max(d.0.hypot(d.1)); }
        }
        if let Some(s) = stopped && matches!(b.eng.mode, ControlMode::Hold { .. }) { row.rest = b.t - s; break; }
        if matches!(then, Then::Silent(_)) && silent && row.rest == 0.0 && matches!(b.eng.mode, ControlMode::Hold { .. }) { if let Then::Silent(s) = then { row.rest = since - s; } }
    }
    if let Some(s) = over_since { row.over = f64::max(row.over, b.t - s); }
    CT2.with(|v| for x in v.borrow().iter() { row.outs += 1.0; if x[0] >= row.held { row.held = x[0]; row.speed = x[2]; } });
    row
}

#[test]
fn zz_ct2() {
    let part: usize = std::env::var("CT2_PART").map_or(0, |s| s.parse().unwrap());
    let more: i32 = if part == 2 { 10 } else { 1 };
    let mut cases = vec![];
    if part == 0 {
        for w in [What::Nothing, What::NudgeUnderLaw, What::NudgeWhileLevelling, What::WordEnds, What::AnotherCone, What::WordEndsAndStands, What::JumpsNudge, What::JumpsWordEnds] { cases.push((w, Then::GoOn)); }
    } else if part == 2 {
        for w in [What::JumpsNudge, What::JumpsWordEnds] { cases.push((w, Then::GoOn)); }
    } else {
        for w in [What::Nothing, What::WordEnds, What::JumpsNudge] { for t in [Then::Stop(0.01), Then::Stop(0.04), Then::Silent(0.01), Then::Silent(0.04)] { cases.push((w, t)); } }
    }
    println!("ROW {:<22}{:<14}{:<28}{:>5}{:>7}|{:>22}|{:>22}|{:>14}|{:>14}|{:>20}|{:>14}|{:>14}|{:>12}|{:>12}|{:>6}", "what", "then", "ticks", "runs", "outs", "held ms p50 p90 max", "age ms p50 p90 max", "over30 p90 max", "still ms p90mx", "ball mm p50 p90 max", "off certified", "off the cone", "exits/false", "rest p50 max", "trips");
    for (what, then) in cases {
        for (name, _, spacing) in spacings().into_iter().filter(|s| ["the grid's", "the greatest now and then", "any"].contains(&s.0)) {
            let jobs: Vec<(usize, f64)> = (0..2).flat_map(|s| (0..56 * more).map(move |i| (s, 0.45 + 0.1 / f64::from(more) * f64::from(i)))).collect();
            let next = std::sync::atomic::AtomicUsize::new(0);
            let rows: Vec<Row> = std::thread::scope(|sc| {
                let hs: Vec<_> = (0..4).map(|_| sc.spawn(|| {
                    let tape = Tape::load(); let st = [tape.stream("a"), tape.stream("b")]; let mut out = vec![];
                    loop { let n = next.fetch_add(1, std::sync::atomic::Ordering::Relaxed); let Some(&(s, tx)) = jobs.get(n) else { break out }; out.push(run(&tape, &st[s], tx, what, then, spacing, 1000 + n as u64)); }
                })).collect();
                hs.into_iter().flat_map(|h| h.join().unwrap()).collect()
            });
            let q = |f: &dyn Fn(&Row) -> f64, p: f64| { let mut v: Vec<f64> = rows.iter().map(f).collect(); v.sort_by(f64::total_cmp); v[((v.len() - 1) as f64 * p).round() as usize] };
            let sum = |f: &dyn Fn(&Row) -> f64| rows.iter().map(f).sum::<f64>();
            println!("ROW {:<22}{:<14}{:<28}{:>5}{:>7}|{:>7.1}{:>7.1}{:>8.1}|{:>7.1}{:>7.1}{:>8.1}|{:>7.0}{:>7.0}|{:>7.0}{:>7.0}|{:>6.2}{:>7.2}{:>7.2}|{:>7.2}{:>7.2}|{:>7.2}{:>7.2}|{:>6}{:>6}|{:>6.0}{:>6.0}|{:>6}",
                format!("{what:?}"), format!("{then:?}"), name, rows.len(), sum(&|r| r.outs),
                1e3 * q(&|r| r.held, 0.5), 1e3 * q(&|r| r.held, 0.9), 1e3 * q(&|r| r.held, 1.0), 1e3 * q(&|r| r.age, 0.5), 1e3 * q(&|r| r.age, 0.9), 1e3 * q(&|r| r.age, 1.0),
                1e3 * q(&|r| r.over, 0.9), 1e3 * q(&|r| r.over, 1.0), 1e3 * q(&|r| r.stood, 0.9), 1e3 * q(&|r| r.stood, 1.0),
                q(&|r| r.ball, 0.5), q(&|r| r.ball, 0.9), q(&|r| r.ball, 1.0), q(&|r| r.off, 0.9), q(&|r| r.off, 1.0), q(&|r| r.cone, 0.9), q(&|r| r.cone, 1.0),
                sum(&|r| r.exits), sum(&|r| r.false_exits), 1e3 * q(&|r| r.rest, 0.5), 1e3 * q(&|r| r.rest, 1.0), sum(&|r| r.trips));
        }
    }
}
