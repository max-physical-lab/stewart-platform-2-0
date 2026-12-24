//! Differential evolution (current-to-pbest, one island a core) over whole streams: where the targets jump and when, and every tick spacing on its own.
//!   hunt GOAL SECONDS SEED      GOAL: far | arc | play | read | inst | work | chain | chainplay
//!   hunt show GOAL GENE...      the stream of a genome, tick by tick
use cbm::*;
use sp2_core::engine::EngineCmd;
use sp2_core::tag_grid::{A_G, filter_spacing_window};
use sp2_core::wire::BoardState;
use std::sync::Mutex;
use std::time::{Duration, Instant};

const NT: usize = 7;
const ND: usize = 72;
/// start (2), targets (gap, lean, azimuth), silences (from, long, how), trim (3 x at, how much), spacings
const N: usize = 2 + 3 * NT + 3 + 6 + ND;
type G = [f64; N];

fn play(goal: &str, g: &G, rig: Rig, trace: bool) -> Seen {
    let (lo, hi) = filter_spacing_window(800.0);
    // HI: no tick longer than that (s); PAST: every target past the cap is by exactly that (mm)
    let env = |k: &str| std::env::var(k).ok().and_then(|v| v.parse::<f64>().ok());
    let hi = env("HI").unwrap_or(hi);
    let chain = goal.starts_with("chain");
    let rho = 150.0 + rig.pivot.iter().map(|v| v * v).sum::<f64>().sqrt();
    let az = |u: f64| u * std::f64::consts::TAU;
    let start = rig.leaned(rig.cap * 0.98 * g[0].sqrt(), az(g[1]));
    let mut b = Bench::at(rig, &start).unwrap();
    b.deep = !matches!(goal, "far" | "read" | "work" | "chain" | "next") || trace;
    b.trace = trace;
    b.payable = goal == "next" || trace;
    b.say(Some(rig.region()));
    let mut targets = [(0.0, start); NT];
    let mut at = 0.0;
    for k in 0..NT {
        let u = &g[2 + 3 * k..5 + 3 * k];
        // a chain's goal: a target a hair off the cone (past the cap by up to 0.05 mm, or its home moved)
        let past = if chain && u[1] > 0.5 { env("PAST").unwrap_or((u[1] - 0.5) * 2.0 * 0.05) / rho / DEG } else { 0.0 };
        let share = if u[1] > 0.4 { 1.0 - 1e-12 } else { (u[1] / 0.4).sqrt() };
        targets[k] = (at, rig.leaned(rig.cap * share + past, az(u[2])));
        at += 0.004 * 60f64.powf(u[0]);
    }
    let s = &g[2 + 3 * NT..];
    let whole = 0.35;
    let mute = (s[0] * whole, s[0] * whole + if s[1] > 0.5 { (s[1] - 0.5) * 0.3 } else { -1.0 }, s[2] > 0.5);
    let trims = &s[3..9];
    let mut trimmed = [false; 3];
    let with_trim = matches!(goal, "read" | "inst");
    for k in 0..ND + 24 {
        let t = b.t - b.t0;
        let dt = if k < ND { lo * (hi / lo).powf(g[N - ND + k]) } else { DT }.clamp(lo, hi);
        if with_trim {
            for j in 0..3 {
                if !trimmed[j] && t >= trims[2 * j] * whole && trims[2 * j + 1] > 0.3 {
                    trimmed[j] = true;
                    let c = (trims[2 * j + 1] - 0.3) * 0.04 * if j % 2 == 0 { 1.0 } else { -1.0 };
                    b.eng.apply_cmd(EngineCmd::SetCalZero(Some([c; 6])));
                }
            }
        }
        if t >= mute.0 && t < mute.1 {
            if mute.2 {
                // a target older than the last: its time is over
                let (_, pose) = targets[0];
                b.eng.apply_cmd(EngineCmd::SetPoseTarget { pose, expires_at: b.t - 0.01 });
            }
        } else {
            let k = targets.iter().rposition(|x| x.0 <= t).unwrap();
            if k > 0 { b.send(targets[k - 1].1); } // (two in one tick: the later one counts)
            b.send(targets[k].1);
        }
        b.tick(dt, BoardState::On);
        if b.s.trip.is_some() { break; }
    }
    b.s.clone()
}

fn score(goal: &str, s: &Seen) -> f64 {
    let trip = if s.trip.is_some() { 1e6 } else { 0.0 };
    match goal {
        "far" => s.far,
        "arc" => s.arc,
        "play" | "chainplay" => s.play,
        "read" => trip + s.read,
        "inst" => s.inst,
        "next" => s.next,
        "work" => 1000.0 * (s.unver + s.short) as f64 + s.cut as f64 + s.read / A_G,
        "chain" => s.chained + s.exits as f64 * 1e-3,
        _ => panic!("{goal}?"),
    }
}

fn rig_asked() -> Rig {
    let mut r = rig();
    let env = |k: &str| std::env::var(k).ok().and_then(|v| v.parse::<f64>().ok());
    if let Some(z) = env("PIV") { r.pivot[2] += z; }
    if let Some(c) = env("CAP") { r.cap = c; }
    r
}

fn main() {
    let a: Vec<String> = std::env::args().skip(1).collect();
    let rig = rig_asked();
    if a[0] == "show" {
        // hunt show GOAL FILE [quiet]
        let g: Vec<f64> = std::fs::read_to_string(&a[2]).unwrap().split_whitespace().map(|v| v.parse().unwrap()).collect();
        println!("{:?}", play(&a[1], &g.try_into().unwrap(), rig, a.len() < 4));
        return;
    }
    let (goal, secs, seed) = (a[0].clone(), a[1].parse::<u64>().unwrap(), a[2].parse::<u64>().unwrap());
    let end = Instant::now() + Duration::from_secs(secs);
    let best: Mutex<Vec<(f64, G, Seen)>> = Mutex::new(vec![]);
    let runs = std::sync::atomic::AtomicU64::new(0);
    let least = Mutex::new((0u64, 0u64, 0u64, 0usize, 0.0f64, 0.0f64));
    std::thread::scope(|sc| {
        for island in 0..4u64 {
            let (goal, best, runs, least) = (goal.as_str(), &best, &runs, &least);
            std::thread::Builder::new().stack_size(64 << 20).spawn_scoped(sc, move || {
                let mut r = Rng((seed * 4 + island + 1).wrapping_mul(0x9E37_79B9_7F4A_7C15));
                let ask = |g: &G| {
                    let s = play(goal, g, rig, false);
                    runs.fetch_add(1, std::sync::atomic::Ordering::Relaxed);
                    let mut l = least.lock().unwrap();
                    *l = (l.0 + s.unver, l.1 + s.short, l.2 + s.exits, l.3 + usize::from(s.trip.is_some()), l.4.max(s.far), l.5.max(s.read));
                    (score(goal, &s), s)
                };
                while Instant::now() < end {
                    const POP: usize = 40;
                    let mut pop: Vec<(f64, G, Seen)> = (0..POP).map(|_| {
                        let g: G = std::array::from_fn(|_| r.u());
                        let (f, s) = ask(&g);
                        (f, g, s)
                    }).collect();
                    let (mut top, mut stale) = (f64::MIN, 0);
                    while stale < 60 && Instant::now() < end {
                        pop.sort_by(|a, b| b.0.total_cmp(&a.0));
                        for i in 0..POP {
                            let (f, cr) = (0.3 + 0.6 * r.u(), if r.u() < 0.5 { 0.15 } else { 0.85 });
                            let (p, x, y) = (r.k(6), r.k(POP), r.k(POP));
                            let must = r.k(N);
                            let g: G = std::array::from_fn(|j| {
                                if j != must && r.u() > cr { return pop[i].1[j]; }
                                let v = pop[i].1[j] + f * (pop[p].1[j] - pop[i].1[j]) + f * (pop[x].1[j] - pop[y].1[j]);
                                // (over an edge: half way back to it)
                                if v < 0.0 { 0.5 * pop[i].1[j] } else if v > 1.0 { 0.5 + 0.5 * pop[i].1[j] } else { v }
                            });
                            let (s, seen) = ask(&g);
                            if s >= pop[i].0 { pop[i] = (s, g, seen); }
                        }
                        let now = pop.iter().map(|p| p.0).fold(f64::MIN, f64::max);
                        if now > top + 1e-6 * top.abs() { top = now; stale = 0 } else { stale += 1 }
                    }
                    pop.sort_by(|a, b| b.0.total_cmp(&a.0));
                    best.lock().unwrap().push(pop.swap_remove(0));
                }
            }).unwrap();
        }
    });
    let mut best = best.into_inner().unwrap();
    best.sort_by(|a, b| b.0.total_cmp(&a.0));
    println!("{goal} seed {seed}: {} streams, {} climbs; tops {:?}", runs.into_inner(), best.len(), best.iter().take(8).map(|b| (b.0 * 1e4).round() / 1e4).collect::<Vec<_>>());
    let l = least.into_inner().unwrap();
    println!("over all of them: unverified {}, shortfalls {}, exits {}, trips {}, far {:.4} mm, reading {:.0}", l.0, l.1, l.2, l.3, l.4, l.5);
    println!("{:?}", best[0].2);
    println!("GENE {}", best[0].1.iter().map(|v| format!("{v}")).collect::<Vec<_>>().join(" "));
}
