"""Research only: counts, in the tube of either code, each time a balance leaves its cone and how long the plate then goes on being aimed at the last
target it had there. python3 probe.py [FILE]"""
import pathlib
import sys

p = pathlib.Path(sys.argv[1] if len(sys.argv) > 1 else "rtcore/crates/sp2-core/src/engine/tube.rs")
s = p.read_text()


def put(a, b):
    global s
    assert s.count(a) == 1, (a, s.count(a))
    s = s.replace(a, b)


put("type Pose = [f64; LEGS];\n", """type Pose = [f64; LEGS];

thread_local! {
    /// [s aimed at the last target in the cone, ticks of it, speed at the exit (mm/s, ball metric), 1: let go / 0: back in the cone]
    pub static CT2: std::cell::RefCell<Vec<[f64; 4]>> = const { std::cell::RefCell::new(Vec::new()) };
}
""")
put("    outside: bool,\n}", "    outside: bool,\n    ct2: Option<[f64; 4]>,\n}")
put("            outside: false,\n        }", "            outside: false,\n            ct2: None,\n        }")
sig = "    pub fn aim(&mut self, f: &PoseFilter, dt: f64, target: &Pose, rx_s: f64) -> Pose {\n"
put(sig, sig + """        let (was, last) = (self.direct && self.len == 1, self.rx_s[0]);
        let a = self.aim_was(f, dt, target, rx_s);
        let now = self.direct && self.len == 1;
        static ONCE: std::sync::Once = std::sync::Once::new();
        ONCE.call_once(|| eprintln!("CT2 the probe runs"));
        if now && !was {
            eprintln!("CT2 in the cone");
        }
        if was && !now {
            let k = scale(self.rho);
            let speed = (0..LEGS).map(|i| (f.v[i] * k[i]).powi(2)).sum::<f64>().sqrt();
            self.ct2 = Some([0.0, 0.0, speed, last]);
        }
        if let Some([s, n, speed, last]) = self.ct2 {
            if now || self.aimed_rx_s > last {
                let row = [s, n, speed, if now { 0.0 } else { 1.0 }];
                CT2.with(|v| v.borrow_mut().push(row));
                eprintln!("CT2 aimed at the last target of the cone for {:.1} ms ({n} ticks), left at {speed:.1} mm/s, {}", s * 1e3, if now { "back" } else { "let go" });
                self.ct2 = None;
            } else {
                self.ct2 = Some([s + dt, n + 1.0, speed, last]);
            }
        }
        a
    }

    fn aim_was(&mut self, f: &PoseFilter, dt: f64, target: &Pose, rx_s: f64) -> Pose {
""")
p.write_text(s)
