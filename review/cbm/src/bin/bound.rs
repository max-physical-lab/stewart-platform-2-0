//! What the cranks of a filter in the cone can be accelerated at any instant, from the kinematics and not from the engine's own check; whether the sets the
//! argument calls convex are; and whether the distance told is no less than the ball metric's.
use cbm::*;
use sp2_core::engine::TiltRegion;
use sp2_core::tag_grid::{A_G, FILTER_DT_MAX_S, V_G};

/// d q / d (roll, pitch) and the second derivatives (rr, pp, rp), per leg, at the cone's pose (roll, pitch)
fn der(rig: &Rig, r: f64, p: f64) -> Option<([[f64; 6]; 2], [[f64; 6]; 3])> {
    const H: f64 = 0.02;
    let q = |a: f64, b: f64| rig.q(&rig.at([0.0; 3], r + a * H, p + b * H, 0.0));
    let (o, rp, rm, pp, pm) = (q(0., 0.)?, q(1., 0.)?, q(-1., 0.)?, q(0., 1.)?, q(0., -1.)?);
    let (a, b, c, d) = (q(1., 1.)?, q(1., -1.)?, q(-1., 1.)?, q(-1., -1.)?);
    let f = |g: &dyn Fn(usize) -> f64| -> [f64; 6] { std::array::from_fn(g) };
    Some((
        [f(&|i| (rp[i] - rm[i]) / (2.0 * H)), f(&|i| (pp[i] - pm[i]) / (2.0 * H))],
        [
            f(&|i| (rp[i] - 2.0 * o[i] + rm[i]) / (H * H)),
            f(&|i| (pp[i] - 2.0 * o[i] + pm[i]) / (H * H)),
            f(&|i| (a[i] - b[i] - c[i] + d[i]) / (4.0 * H * H)),
        ],
    ))
}

/// The fastest way (deg/s along the unit (c, s) of (roll, pitch)) the engine's own speed rule admits at (r, p): each axis alone for 25 ms, summed in full.
fn fastest(rig: &Rig, r: f64, p: f64, c: f64, s: f64) -> f64 {
    let at = |a: f64, b: f64| rig.q(&rig.at([0.0; 3], a, b, 0.0));
    let q = at(r, p).unwrap();
    let ok = |v: f64| match (at(r + v * c * FILTER_DT_MAX_S, p), at(r, p + v * s * FILTER_DT_MAX_S)) {
        (Some(a), Some(b)) => (0..6).all(|i| (a[i] - q[i]).abs() + (b[i] - q[i]).abs() <= V_G * FILTER_DT_MAX_S),
        _ => false,
    };
    let (mut lo, mut hi) = (0.0, 200.0);
    for _ in 0..40 {
        let m = 0.5 * (lo + hi);
        if ok(m) { lo = m } else { hi = m }
    }
    lo
}

fn curvature() {
    println!("pivot cap past | gain over (max J / (g/1.03)) | straight stop: most, of A_G, leg, lean, V_G it holds to | any step: most, of A_G, leg, lean, V_G it holds to | fastest crank deg/s");
    let asked: Vec<f64> = std::env::args().skip(2).map(|v| v.parse().unwrap()).collect();
    let all = [(0.0, 0.0), (-20.0, 0.0), (20.0, 0.0), (40.0, 0.0), (-40.0, 0.0), (0.0, 8.0), (0.0, 12.0), (0.0, 16.0), (15.0, 24.0), (-30.0, 24.0), (60.0, 20.0)];
    let cones: Vec<(f64, f64)> = if asked.is_empty() { all.to_vec() } else { asked.chunks(2).map(|c| (c[0], c[1])).collect() };
    for (dz, cap) in cones {
        let mut rig = rig();
        rig.pivot[2] += dz;
        if cap > 0.0 { rig.cap = cap; }
        let region = rig.region();
        let Some(g) = region.cbm_gains(&rig.ik) else { println!("{dz:+} {:.1}: no gains", rig.cap); continue };
        let rho = 150.0 + rig.pivot.iter().map(|v| v * v).sum::<f64>().sqrt();
        for past_mm in [0.0, 0.75, 1.5] {
            let top = rig.cap + past_mm / rho / DEG;
            let (mut over, mut stop, mut any, mut vc) = (0.0f64, (0.0f64, 0, 0.0, f64::INFINITY), (0.0f64, 0, 0.0, f64::INFINITY), 0.0f64);
            let mut lost = 0;
            for ring in 0..=24 {
                for turn in 0..if ring == 0 { 1 } else { 120 } {
                    let l = top * f64::from(ring) / 24.0;
                    let x = rig.leaned(l, f64::from(turn) * 3.0 * DEG);
                    let Some((j, h)) = der(&rig, x[3], x[4]) else { lost += 1; continue };
                    for i in 0..6 {
                        over = over.max(j[0][i].abs() / g[3] * 1.03).max(j[1][i].abs() / g[4] * 1.03);
                    }
                    for way in 0..60 {
                        let (s, c) = (f64::from(way) * 6.0 * DEG).sin_cos();
                        let v = fastest(&rig, x[3], x[4], c, s);
                        for i in 0..6 {
                            vc = vc.max(v * (j[0][i] * c + j[1][i] * s).abs());
                            let bent = v * v * (h[0][i] * c * c + h[1][i] * s * s + 2.0 * h[2][i] * c * s).abs();
                            let straight = A_G * (j[0][i] * c + j[1][i] * s).abs() / (g[3] * c.abs() + g[4] * s.abs());
                            let one = A_G * (j[0][i].abs() / g[3]).max(j[1][i].abs() / g[4]);
                            for (what, a) in [(&mut stop, straight), (&mut any, one)] {
                                let to = V_G * ((A_G - a).max(0.0) / bent).sqrt();
                                what.3 = what.3.min(to);
                                if a + bent > what.0 { (what.0, what.1, what.2) = (a + bent, i, l); }
                            }
                        }
                    }
                }
            }
            println!(
                "{dz:+} {:.1} +{past_mm} | {over:.4} | {:.0} {:.4} leg {} lean {:.1} V_G {:.1} | {:.0} {:.4} leg {} lean {:.1} V_G {:.1} | {vc:.1} | lost {lost}",
                rig.cap, stop.0, stop.0 / A_G, stop.1, stop.2, stop.3, any.0, any.0 / A_G, any.1, any.2, any.3
            );
        }
    }
    println!("(A_G {A_G:.1}, V_G {V_G:.2})");
}

fn convex() {
    let rig = rig();
    for cap in [8.0, 21.2, 30.0, 45.0] {
        let region = TiltRegion::new(rig.home, rig.pivot, cap).unwrap();
        let d2 = |r: f64, p: f64| region.dist(&[rig.home[0], rig.home[1], rig.home[2], r, p, 0.0]);
        for mm in [0.01, 0.75, 1.5] {
            // the set's edge in (roll, pitch), and the midpoints (and quarters) of every chord of it
            const N: usize = 1440;
            let edge: Vec<(f64, f64)> = (0..N).map(|k| {
                let (s, c) = (k as f64 / N as f64 * std::f64::consts::TAU).sin_cos();
                let (mut lo, mut hi) = (0.0, 89.0);
                for _ in 0..60 { let m = 0.5 * (lo + hi); if d2(m * c, m * s) <= mm { lo = m } else { hi = m } }
                (lo * c, lo * s)
            }).collect();
            let mut most = (f64::MIN, 0, 0);
            for i in 0..N {
                for k in 1..N / 2 {
                    let j = (i + k) % N;
                    for f in [0.5, 0.25] {
                        let d = d2(edge[i].0 + f * (edge[j].0 - edge[i].0), edge[i].1 + f * (edge[j].1 - edge[i].1)) - mm;
                        if d > most.0 { most = (d, i, k); }
                    }
                }
            }
            // six coordinates: two points in the set, any point between them
            let (mut r, mut six, mut n) = (Rng(7), f64::MIN, 0);
            let mut told = f64::MIN;
            while n < 400_000 {
                let mut one = || loop {
                    let (l, a) = ((cap + 0.5) * if r.u() < 0.7 { 1.0 - 0.03 * r.u() } else { r.u().sqrt() }, r.u() * std::f64::consts::TAU);
                    let x: P = [rig.home[0] + mm * r.n() * 0.4, rig.home[1] + mm * r.n() * 0.4, rig.home[2] + mm * r.n() * 0.4, l * a.cos(), l * a.sin(), mm / 245.0 / DEG * r.n() * 0.4];
                    if region.dist(&x) <= mm { return x; }
                };
                let (a, b) = (one(), one());
                let f = r.u();
                let x: P = std::array::from_fn(|i| a[i] + f * (b[i] - a[i]));
                let d = region.dist(&x);
                six = six.max(d - mm);
                let mut t = sp2_core::engine::tube::Tube::new();
                t.enter(&[0.0; 6], Some(region));
                told = told.max(apart(&t.pose(&x), &t.pose(&region.cbm_nearest(&x))) - d);
                n += 1;
            }
            println!("cap {cap} within {mm} mm: (roll, pitch) chords leave it by {:.2e} mm at most (edge {} + {}); six coordinates {six:.2e} mm; the ball metric over the distance told {told:.2e} mm", most.0, most.1, most.2);
        }
    }
}

fn main() {
    let what = std::env::args().nth(1).unwrap_or_default();
    if what != "convex" { curvature(); }
    if what != "curvature" { convex(); }
}
