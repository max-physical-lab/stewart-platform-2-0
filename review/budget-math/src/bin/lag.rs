// lag: how far behind sines of tilt the plate runs (ms), in 8 directions, and what a tick costs (us) on them and on the two REAL streams
include!("../common.rs");
fn cost(what: &str, mut us: Vec<f32>) { us.sort_by(f32::total_cmp); let n = us.len(); println!("{what}: ticks {n}, median {:.1} us, p99 {:.1}, most {:.1}", us[n / 2], us[n * 99 / 100], us[n - 1]); }
fn main() {
    let (rig, doc) = rig(); let mut r = Rng(5); let mut all = vec![];
    let gaps: [(&str, fn(usize) -> f64); 3] = [("1.25 ms", |_| DT), ("25 ms every 40", |k| if k % 40 == 0 { 0.025 } else { DT }), ("0.65 to 2.4 ms", |k| [0.65e-3, 1.25e-3, 2.4e-3, 0.7e-3, 1.9e-3][k % 5])];
    for (spaced, gap) in gaps { for (amp, hz) in [(10.0, 1.0), (5.0, 2.0), (2.0, 3.0), (8.0, 1.0), (10.0, 2.0)] {
        let mut lags = vec![]; let (mut peak, mut far) = (0.0f64, 0.0f64);
        for d in 0..8 { let dir = f64::from(d) / 8.0 * TAU / 2.0; let w = TAU * hz; let mut b = Bench::at(rig, &rig.tilted(0.0, 0.0)); b.say(Some(rig.region())); let t0 = b.t; let (mut sent, mut s, mut c, mut k) = (-1.0, 0.0, 0.0, 0);
            while b.t - t0 < 5.0 { let t = b.t - t0; if (t * 120.0).floor() > sent { sent = (t * 120.0).floor(); let l = amp * (w * t).sin(); b.send(rig.tilted(l * dir.cos(), l * dir.sin())); }
                let was = b.t; k += 1; b.tick(gap(k), BoardState::On, &mut r); let t = b.t - t0;
                if t >= 1.0 { let x = b.eng.setpoint[3] * dir.cos() + b.eng.setpoint[4] * dir.sin(); s += x * (w * t).sin() * (b.t - was); c += x * (w * t).cos() * (b.t - was); } }
            lags.push((-c).atan2(s) / w * 1e3); peak = peak.max(b.e.peak); far = far.max(b.e.far); all.extend(b.us.iter().skip(8)); }
        lags.sort_by(f64::total_cmp); println!("{spaced}, +-{amp} deg at {hz} Hz: lag {:.1} to {:.1} ms, peak {peak:.0}, far {far:.3}", lags[0], lags[7]);
    } }
    cost("sines", all);
    for name in doc.as_object().unwrap().keys().filter(|k| doc[k.as_str()][0].as_array().is_some_and(|r| r.len() == 3)) {
        let rows: Vec<[f64; 3]> = doc[name.as_str()].as_array().unwrap().iter().map(vec3).collect(); let mut us = vec![];
        for _ in 0..5 { let mut b = Bench::at(rig, &rig.tilted(rows[0][1], rows[0][2])); b.say(Some(rig.region())); let (t0, mut next) = (b.t, 0);
            while next < rows.len() { while next < rows.len() && rows[next][0] - rows[0][0] <= b.t - t0 { b.send(rig.tilted(rows[next][1], rows[next][2])); next += 1; } b.tick(DT, BoardState::On, &mut r); }
            us.extend(b.us.iter().skip(8)); }
        cost(name, us);
    }
    let mut us = vec![]; for seed in 0..200 { let mut b = Bench::at(rig, &rig.tilted(0.0, 0.0)); b.say(Some(rig.region())); let (t0, mut q) = (b.t, Rng(seed)); let (mut next, mut tg) = (0.0, (0.0, 0.0));
        while b.t - t0 < 3.0 { let t = b.t - t0; if t >= next { next = t + q.r(0.02, 0.3); let a = q.n() * TAU; tg = (20.8 * a.cos(), 20.8 * a.sin()); } if b.seq % 7 == 0 { b.send(rig.tilted(tg.0, tg.1)); } b.tick(6.3e-4 * 39.6f64.powf(q.n()), BoardState::On, &mut r); }
        us.extend(b.us.iter().skip(8)); }
    cost("jumps", us);
}
