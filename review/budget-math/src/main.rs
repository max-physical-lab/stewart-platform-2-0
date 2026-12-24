// adv FAMILY FROM COUNT [trace]: cone law trim late take nudge ends all stall bare
include!("common.rs");
fn main() {
    let a: Vec<String> = std::env::args().collect();
    let (rig, _doc) = rig();
    let (from, n): (u64, u64) = (a[2].parse().unwrap(), a[3].parse().unwrap());
    if a.len() > 4 { let e = run(&a[1], from, rig, true); println!("{} peak {:.0} at {} trip {:?} lost {:?}", e.what, e.peak, e.mode, e.trip, e.lost); return; }
    let next = std::sync::atomic::AtomicU64::new(from);
    let ends: Vec<End> = std::thread::scope(|s| {
        let hs: Vec<_> = (0..4).map(|_| s.spawn(|| { let mut v = vec![]; loop { let k = next.fetch_add(1, std::sync::atomic::Ordering::Relaxed); if k >= from + n { break v; } v.push(run(&a[1], k, rig, false)); } })).collect();
        hs.into_iter().flat_map(|h| h.join().unwrap()).collect()
    });
    let tot = |f: &dyn Fn(&End) -> u64| (ends.iter().map(f).sum::<u64>(), ends.iter().filter(|e| f(e) > 0).count());
    println!("== {} seeds {from}+{n}: ticks {} moving {}", a[1], tot(&|e| e.ticks).0, tot(&|e| e.nonhold).0);
    println!("tripped {}  lossy-board faults {}  over A_G {}  shortfalls {:?} unverified {:?} budget_out {:?} tube_exits {:?} violations {:?}",
        ends.iter().filter(|e| e.trip.is_some()).count(), ends.iter().filter(|e| e.lost.is_some()).count(), ends.iter().filter(|e| e.peak > A_G * 1.0001).count(),
        tot(&|e| e.short), tot(&|e| e.unver), tot(&|e| e.budget), tot(&|e| e.exits), tot(&|e| e.viol));
    let mx = |f: &dyn Fn(&End) -> f64| ends.iter().map(f).fold(0.0, f64::max);
    println!("peak {:.0} (A_G {A_G:.0})  stride {:.4} (V_G*25ms {:.4})  far from cone {:.3} mm  fastest frame {:.1} deg/s", mx(&|e| e.peak), mx(&|e| e.stride), V_G * 0.025, mx(&|e| e.far), mx(&|e| e.vmax));
    let mut w: Vec<_> = ends.iter().collect(); w.sort_by(|a, b| b.peak.total_cmp(&a.peak));
    for e in ends.iter().filter(|e| e.short + e.unver > 0).take(12) { println!("  CNT {} | {} | short {} unv {} peak {:.0}", e.what, e.mode, e.short, e.unver, e.peak); }
    for e in w.iter().take(5) { println!("  peak {:.0} far {:.2} stride {:.3} | {} | {} | short {} unv {}", e.peak, e.far, e.stride, e.what, e.mode, e.short, e.unver); }
    let over = |mm: f64| ends.iter().filter(|e| e.far > mm).count();
    println!("  FAR over 0.75: {} over 1.0: {} over 1.25: {} over 1.5: {}", over(0.75), over(1.0), over(1.25), over(1.5));
    let mut w: Vec<_> = ends.iter().collect(); w.sort_by(|a, b| b.far.total_cmp(&a.far));
    for e in w.iter().take(14) { println!("  FAR {:.3} stride {:.3} | {} | at {}", e.far, e.stride, e.what, e.farat); }
    if a[1].starts_with("ball") {
        let over = |mm: f64| ends.iter().filter(|e| e.off > mm).count();
        println!("  OFF what is certified: most {:.3} mm; over 0.75: {} over 1.0: {} over 1.5: {} of {}", mx(&|e| e.off), over(0.75), over(1.0), over(1.5), ends.len());
        let mut w: Vec<_> = ends.iter().collect(); w.sort_by(|a, b| b.off.total_cmp(&a.off));
        for e in w.iter().take(8) { println!("  OFF {:.3} exits {} | {} | at {}", e.off, e.exits, e.what, e.offat); }
    }
    let mut trips: BTreeMap<String, (u32, String)> = BTreeMap::new();
    for e in &ends { for t in e.trip.iter().chain(e.lost.iter()) { let key: String = t.chars().filter(|c| !c.is_ascii_digit()).take(50).collect(); let x = trips.entry(key).or_insert((0, format!("{t} | {}", e.what))); x.0 += 1; } }
    for (k, (c, eg)) in trips { println!("  TRIP {c} x {k} :: {eg}"); }
    println!("  tripped without having stood still since the takeover: {}", ends.iter().filter(|e| e.trip.is_some() && !e.stood).count());
}
