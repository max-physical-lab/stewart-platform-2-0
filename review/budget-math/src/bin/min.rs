// min: the 3.5 mm stream with its numbers rounded, its parts left out and its numbers nudged: how far each goes from the cone (mm)
#![allow(dead_code)]
mod evo { include!("evo.rs"); pub fn go() {
    let (rig, _) = rig(); let g = worst(); let far = |g: &G| eval(g, rig, false).far;
    let rounded = |d: i32| { let k = 10f64.powi(d); let f = |x: f64| (x * k).round() / k; let k5 = |x: f64| (x * 1e6 / 10f64.powi(4 - d.min(4))).round() * 10f64.powi(4 - d.min(4)) / 1e6; let mut g = g.clone(); g.start = (f(g.start.0), f(g.start.1)); for t in &mut g.tg { *t = (f(t.0), f(t.1), f(t.2)); } for l in &mut g.late { *l = (f(l.0), k5(l.1).max(6.3e-4)); } g };
    println!("as found {:.3}", far(&g)); for d in 1..=6 { println!("rounded to {d}: {:.3}", far(&rounded(d))); }
    for i in 0..g.late.len() { let mut h = g.clone(); h.late.remove(i); println!("without late {i}: {:.3}", far(&h)); } for i in 1..g.tg.len() { let mut h = g.clone(); h.tg.remove(i); println!("without target {i}: {:.3}", far(&h)); }
    let mut h = g.clone(); h.late.clear(); println!("no late: {:.3}", far(&h));
    for s in [1e-4, 1e-3, 1e-2] { let mut r = Rng(7); let mut v: Vec<f64> = (0..200).map(|_| { let mut h = g.clone(); h.start.0 += s * r.r(-1.0, 1.0); h.start.1 += s * r.r(-1.0, 1.0); for t in &mut h.tg { t.2 += s * r.r(-1.0, 1.0); } far(&h) }).collect(); v.sort_by(f64::total_cmp); println!("nudged by {s}: least {:.3} median {:.3} most {:.3}, over 0.75: {} of 200, over 1.5: {}", v[0], v[100], v[199], v.iter().filter(|x| **x > 0.75).count(), v.iter().filter(|x| **x > 1.5).count()); }
    // what random streams of this kind give, by how they are drawn
    for sp in 0..2 { let mut r = Rng(3); let mut v: Vec<(f64, G)> = (0..20000).map(|_| { let mut g = new(&mut r); if sp == 0 { g.sp = 1 + r.k(1 << 30) as u64; } else { g.sp = 0; } (far(&g), g) }).collect(); v.sort_by(|a, b| b.0.total_cmp(&a.0)); println!("random, sp {sp}: over 0.75 {} over 1.5 {} of 20000, tops {:?}", v.iter().filter(|x| x.0 > 0.75).count(), v.iter().filter(|x| x.0 > 1.5).count(), v.iter().take(6).map(|x| x.0).collect::<Vec<_>>()); println!("{:?}", v[0].1); }
} }
fn main() { evo::go(); }
