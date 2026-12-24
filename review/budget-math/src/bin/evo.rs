// evo far|peak|stride SECONDS SEED: climbs to the worst stream (LAW=1: targets no faster than 52.6 deg/s). evo worst: replays the 3.5 mm one
include!("../common.rs");
#[derive(Clone, Debug)]
struct G { start: P2, tg: Vec<(f64, f64, f64)>, base: f64, late: Vec<(f64, f64)>, sp: u64 } // targets (from, lean share, azimuth), late ticks (at, span)
fn eval(g: &G, rig: Rig, trace: bool) -> End {
    let law = std::env::var("LAW").is_ok(); let mut at = g.start; let mut r = Rng(9); let mut q = Rng(g.sp); let cap = rig.cap;
    let mut b = Bench::at(rig, &rig.tilted(g.start.0, g.start.1)); b.say(Some(rig.region())); b.e.far = 0.0; let mut ml = 0.0f64;
    let t0 = b.t; let (mut k, mut l) = (-1.0, 0);
    while b.t - t0 < 0.5 && !b.dead() { let t = b.t - t0;
        if (t * 120.0).floor() > k { k = (t * 120.0).floor(); let i = g.tg.partition_point(|x| x.0 <= t).max(1) - 1; let (_, s, a) = g.tg[i];
            let (x, y) = (cap * s * a.cos(), cap * s * a.sin()); let lean = (x.to_radians().cos() * y.to_radians().cos()).acos().to_degrees(); let f = if lean > cap { cap / lean * (1.0 - 1e-12) } else { 1.0 }; let (mut x, mut y) = (x * f, y * f); if law { let d = (x - at.0).hypot(y - at.1); let m = 52.6 / 120.0; if d > m { x = at.0 + (x - at.0) * m / d; y = at.1 + (y - at.1) * m / d; } at = (x, y); } b.send(rig.tilted(x, y)); }
        let mut dt = if g.sp > 0 { 6.3e-4 * 39.6f64.powf(q.n()) } else { g.base }; if l < g.late.len() && t >= g.late[l].0 { dt = g.late[l].1; l += 1; }
        b.tick(dt, BoardState::On, &mut r); let s = b.eng.setpoint; ml = ml.max((s[3].to_radians().cos() * s[4].to_radians().cos()).acos().to_degrees()); b.e.vmax = ml;
        if trace { let c = b.tube.coords(&b.eng.setpoint); println!("{:.5} dt {:.5} roll {:.3} pitch {:.3} dist {:.3} v {:.0} a {:.0}", b.t - t0, dt, b.eng.setpoint[3], b.eng.setpoint[4], b.rig.region().dist(&c), b.g.prev_v_deg_s.iter().fold(0.0f64, |m, v| m.max(v.abs())), b.g.last_a.map_or(0.0, |a| a.iter().fold(0.0f64, |m, v| m.max(*v)))); }
    }
    b.e.clone()
}
fn new(r: &mut Rng) -> G { let mut t = 0.0; let mut tg = vec![]; while t < 0.7 { tg.push((t, if r.n() < 0.7 { 1.0 } else { r.n() }, r.n() * TAU)); t += r.r(0.02, 0.3); }
    let mut late: Vec<_> = (0..r.k(9)).map(|_| (r.r(0.05, 0.65), 6.3e-4 * 39.6f64.powf(r.n()))).collect(); late.sort_by(|a, b| a.0.total_cmp(&b.0));
    G { start: (r.r(-13.0, 13.0), r.r(-13.0, 13.0)), tg, base: [DT, 2.4e-3, 5e-3][r.k(3)], late, sp: if r.n() < 0.7 { 1 + r.k(1 << 30) as u64 } else { 0 } } }
fn mutate(g: &G, r: &mut Rng) -> G { let mut g = g.clone(); let s = 10f64.powf(-3.0 * r.n());
    for _ in 0..1 + r.k(3) { match r.k(8) { 7 => if g.sp > 0 && r.n() < 0.5 { g.sp = 1 + r.k(1 << 30) as u64; },
        0 => { let i = r.k(g.tg.len()); g.tg[i].2 += s * r.r(-3.0, 3.0); } 1 => { let i = r.k(g.tg.len()); if i > 0 { g.tg[i].0 = (g.tg[i].0 + s * r.r(-0.1, 0.1)).max(1e-3); } g.tg.sort_by(|a, b| a.0.total_cmp(&b.0)); }
        2 => { let i = r.k(g.tg.len()); g.tg[i].1 = (g.tg[i].1 + s * r.r(-1.0, 1.0)).clamp(0.0, 1.0); } 3 => { g.start.0 = (g.start.0 + s * r.r(-5.0, 5.0)).clamp(-14.0, 14.0); g.start.1 = (g.start.1 + s * r.r(-5.0, 5.0)).clamp(-14.0, 14.0); }
        4 if !g.late.is_empty() => { let i = r.k(g.late.len()); g.late[i].0 += s * r.r(-0.1, 0.1); g.late.sort_by(|a, b| a.0.total_cmp(&b.0)); } 5 if !g.late.is_empty() => { let i = r.k(g.late.len()); g.late[i].1 = (g.late[i].1 * (s * r.r(-2.0, 2.0)).exp()).clamp(6.3e-4, 0.025); }
        _ => { if r.n() < 0.6 { g.late.push((r.r(0.02, 0.68), if r.n() < 0.5 { 0.025 } else { 6.3e-4 * 39.6f64.powf(r.n()) })); g.late.sort_by(|a, b| a.0.total_cmp(&b.0)); } else if !g.late.is_empty() { let i = r.k(g.late.len()); g.late.remove(i); } } } } g }
static ALL: [std::sync::atomic::AtomicU64; 4] = [const { std::sync::atomic::AtomicU64::new(0) }; 4]; // over every stream tried: trips, shortfalls, unverified, exits
fn tally(e: End) -> End { for (a, n) in ALL.iter().zip([u64::from(e.trip.is_some()), e.short, e.unver, e.exits]) { a.fetch_add(n, std::sync::atomic::Ordering::Relaxed); } e }
fn score(e: &End, what: &str) -> f64 { match what { "far" => if e.far > 0.0 { 25.0 + e.far } else { e.vmax }, "peak" => e.peak / 1000.0, _ => e.stride } }
fn main() {
    if std::env::args().nth(1).as_deref() == Some("worst") { let (rig, _) = rig(); let e = eval(&worst(), rig, true); println!("far {:.3} mm, tube exits {}, trip {:?}", e.far, e.exits, e.trip); return; }
    let (rig, _) = rig(); let a: Vec<String> = std::env::args().collect(); let (what, secs, seed): (String, u64, u64) = (a[1].clone(), a[2].parse().unwrap(), a[3].parse().unwrap());
    let res: Vec<_> = std::thread::scope(|s| { let hs: Vec<_> = (0..4u64).map(|th| { let what = what.clone(); s.spawn(move || {
        let mut r = Rng(seed * 100 + th); let t = std::time::Instant::now(); let mut n = 0u64; let mut all: Vec<(f64, G)> = vec![];
        while t.elapsed().as_secs() < secs { let (mut best, mut bs) = (new(&mut r), 0.0); for _ in 0..30 { let g = new(&mut r); let e = score(&tally(eval(&g, rig, false)), &what); n += 1; if e > bs { bs = e; best = g; } }
            let mut stale = 0; while stale < 400 && t.elapsed().as_secs() < secs { let g = mutate(&best, &mut r); let e = score(&tally(eval(&g, rig, false)), &what); n += 1; if e > bs { if e > bs + 2e-3 { stale = 0; } bs = e; best = g; } else { stale += 1; } }
            all.push((bs, best)); } (n, all) }) }).collect(); hs.into_iter().map(|h| h.join().unwrap()).collect() });
    let n: u64 = res.iter().map(|x| x.0).sum(); let mut all: Vec<_> = res.into_iter().flat_map(|x| x.1).collect(); all.sort_by(|a, b| b.0.total_cmp(&a.0));
    println!("over all of them: trips, shortfalls, unverified, exits {ALL:?}");
    println!("{what}: {n} streams, {} climbs, tops {:?}", all.len(), all.iter().take(12).map(|x| (x.0 * 1e3).round() / 1e3).collect::<Vec<_>>());
    let g = &all[0].1; println!("{g:?}"); let e = eval(g, rig, a.len() > 4); println!("far {:.3} peak {:.0} stride {:.4} trip {:?} short {} unver {} exits {}", e.far, e.peak, e.stride, e.trip, e.short, e.unver, e.exits);
}
fn worst() -> G {
    G { start: (-10.882333524809816, -1.380227502657716), tg: vec![(0.0, 0.8352711301839457, 2.7615368610021154), (0.13188887260568363, 0.9998199036378085, 2.2713918467895007), (0.31018064348138674, 0.8795032282829541, 3.27226712697173), (0.3419515037522085, 1.0, 1.9613742722965526), (0.40205868448375043, 0.6544472601651986, 4.193808712575095), (0.6222815379149235, 0.29060261822237604, 1.1613771935120523)], base: 0.00125, late: vec![(0.11553063782143051, 0.009679861540743991), (0.17340979536886442, 0.0008285673983229445), (0.21827040439890769, 0.0006309262823082282), (0.25889326893655323, 0.0027026462767452126), (0.3455696782873228, 0.024982493219628005), (0.378572693571257, 0.0012314408440872622), (0.38246639326094634, 0.00970732537385782), (0.4358719262661366, 0.002470580206485763), (0.48996621339958535, 0.0009311017300616712), (0.5299861491338279, 0.008484481269541672)], sp: 714934412 }
}
