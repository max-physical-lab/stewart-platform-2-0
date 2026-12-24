#![allow(clippy::unwrap_used, dead_code)]
use sp2_core::wire::BoardState;
mod common;
#[path = "common/cone_bench.rs"]
mod cone_bench;
use cone_bench::{Bench, STREAM_HZ, Tape, spacings};
/// ZZ=from,count
fn zz_seeds() -> std::ops::Range<u32> {
    let z = std::env::var("ZZ").unwrap();
    let (from, n) = z.split_once(',').unwrap();
    let from: u32 = from.parse().unwrap();
    from..from + n.parse::<u32>().unwrap()
}
#[test]
fn zz_run_cone() {
    if std::env::var("ZZ").is_ok() {
        zz_cone();
    }
}
fn zz_cone() {
    let tape = Tape::load();
    std::panic::set_hook(Box::new(|_| {}));
    let mut ends: std::collections::BTreeMap<String, u32> = Default::default();
    let (mut fastest, mut read) = ((0.0f64, 0u32), (0.0f64, 0u32));
    let mut late = 0.0;
    for seed in zz_seeds() {
        let u = |n: u32| {
            let z = u64::from(seed) * 0x9E37_79B9_7F4A_7C15 ^ u64::from(n).wrapping_mul(0xBF58_476D_1CE4_E5B9);
            let z = (z ^ (z >> 30)).wrapping_mul(0xBF58_476D_1CE4_E5B9);
            let z = (z ^ (z >> 27)).wrapping_mul(0x94D0_49BB_1331_11EB);
            ((z ^ (z >> 31)) >> 11) as f64 / (1u64 << 53) as f64
        };
        let hold = 0.03 * 12f64.powf(u(90));
        let edge = u(91) < 0.6;
        let (_, _, spacing) = spacings()[(u(95) * 5.0) as usize];
        let mut b = Bench::at(tape.ik, &tape.tilted(0.0, 0.0));
        b.say(Some(tape.region()));
        let (mut fast, mut out, mut sent, mut k, t0) = (0.0f64, None, -1.0, 0, b.t);
        let r = std::panic::catch_unwind(std::panic::AssertUnwindSafe(|| {
            while b.t - t0 < 2.5 {
                let t = b.t - t0;
                if (t * STREAM_HZ).floor() > sent {
                    sent = (t * STREAM_HZ).floor();
                    let n = (t / hold).floor() as u32;
                    let lean = tape.cap_deg * if edge { 1.0 } else { u(200 + 2 * n).sqrt() };
                    let turn = u(201 + 2 * n) * std::f64::consts::TAU;
                    b.send(tape.tilted(lean * turn.cos(), lean * turn.sin()));
                }
                let (was, dt) = (b.q, spacing(k));
                out = Some(b.tick_after(dt, BoardState::On));
                k += 1;
                fast = b.q.iter().zip(&was).map(|(a, b)| (a - b).abs().to_degrees()).fold(fast, f64::max);
            }
            out.unwrap()
        }));
        if fast > fastest.0 { fastest = (fast, seed); }
        if b.peak > read.0 { read = (b.peak, seed); }
        late += fast;
        let end = match r {
            Ok(o) => format!("ran, short {} unverified {} exits {}{}", o.crank_shortfalls, o.crank_unverified, o.tube_exits, if o.tube_exits + o.crank_unverified > 0 { format!(", seed {seed}, hold {hold:.3}, edge {edge}, {}", spacings()[(u(95) * 5.0) as usize].0) } else { String::new() }),
            Err(e) => format!("seed {seed}, {}", e.downcast_ref::<String>().map_or("?", |s| &s[..s.len().min(60)])),
        };
        *ends.entry(end).or_default() += 1;
    }
    println!("in the cone: longest step {:.4} deg (seed {}), mean of the longest {:.3}, reading {:.0} (seed {})", fastest.0, fastest.1, late / zz_seeds().count() as f64, read.0, read.1);
    for (e, n) in ends { println!("{n} {e}"); }
}
