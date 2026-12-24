"""Rust mutants of the joints: copies of rtcore/, each fault alone, `cargo test -p sp2-core` in each. python mut.py W names... (W worker dir number)"""
import subprocess,sys,time,re
from pathlib import Path
S=Path(__file__).parent; R=Path("/home/user/stewart-platform-2-0/rtcore")
E="crates/sp2-core/src/engine/"
M={
"01-age-newest-while-braking":(E+"tube.rs","            if aim == *target {\n                self.aimed_rx_s = rx_s;\n            }","            self.aimed_rx_s = rx_s;"),
"02-looks-at-its-stop-now-only":(E+"tube.rs","stops_at(&next, dt, inside)","stops_at(f, dt, inside)"),
"03-no-brake-in-the-cone":(E+"tube.rs","\n            .or_else(|| stops_at(f, dt, inside))",""),
"04-any-start-is-inside":(E+"tube.rs","if region.dist(target) > SAME_MM || !inside(&f.x) {","if region.dist(target) > SAME_MM {"),
"05-cone-gains-never-taken":(E+"tick/stream.rs","follow_with(region.and_then(|r| r.gains(&self.ik)))","follow_with(None)"),
"06-gains-change-in-motion":(E+"tick/stream.rs","            self.tube.certify(region);","            self.tube.certify(region);\n            self.pose_filter.follow_with(region.and_then(|r| r.gains(&self.ik)));"),
"07-cone-gains-stay-for-the-next-stream":(E+"tick/stream.rs","            self.pose_filter\n                .follow_with(region.and_then(|r| r.gains(&self.ik)));","            if region.is_some() { self.pose_filter\n                .follow_with(region.and_then(|r| r.gains(&self.ik))); }"),
"08-cone-at-the-halved-budget":(E+"limits.rs","            budget: A_G,","            budget: a_cap_at(40.0),"),
"09-cone-has-no-speed-limit":(E+"limits.rs","            speed: V_G,","            speed: f64::INFINITY,"),
"10-speeds-cancel-between-axes":(E+"crank_check.rs","                *sum += (a - b).abs();","                *sum += a - b;"),
"11-step-length-not-checked":(E+"crank_check.rs",".any(|d| d.abs() > self.limits.speed * FILTER_DT_MAX_S)",".any(|d| d.is_nan())"),
"12-stops-read-at-the-whole-budget":(E+"crank_check.rs","at.brake_step(h, &hist, self.limits.budget, false, map)","at.brake_step(h, &hist, A_G, false, map)"),
"13-kept-plan-trusted-at-any-spacing":(E+"crank_check.rs","at_rest || self.plan_dt == h","at_rest || self.plan_dt > 0.0"),
"14-gains-read-at-level-only":(E+"region.rs","std::iter::once((0.0, 0.0)).chain(round)","std::iter::once((0.0, 0.0)).chain(round.take(0))"),
"15-half-step-pose":(E+"modes.rs","    (0.5 * (v + after) * dt, after)","    (after * dt, after)"),
"16-pd-in-one-part":(E+"modes.rs","let parts = (dt / PD_SUBSTEP_S).ceil().max(1.0);","let parts = (dt / PD_SUBSTEP_S).min(1.0).max(1.0);"),
"17-exits-counted-by-the-chain-alone":(E+"tube.rs","Some(region) if self.in_force => chain.min(region.dist(x))","Some(region) if self.in_force && region.dist(x) < 0.0 => chain"),
"18-new-stream-keeps-the-old-age":(E+"tube.rs","        self.aimed_rx_s = f64::NAN;\n        self.reset(at);","        self.reset(at);"),
"19-region-ends-with-the-target":(E+"tick/stream.rs","(region, expires_at + REGION_IDLE_S)","(region, expires_at)"),
"20-chain-starts-where-the-filter-stands":(E+"tube.rs","self.pts[0] = region.nearest(x);","self.pts[0] = *x;"),
"21-stop-keeps-the-region":(E+"tick.rs","            EngineCmd::Stop => {\n                self.trim.frozen = true;\n                self.stream.region = None;","            EngineCmd::Stop => {\n                self.trim.frozen = true;"),
"22-speed-limit-without-the-ramps":("crates/sp2-core/src/tag_grid.rs","(JUMP_PER_TICK_RAD / FILTER_DT_MAX_S - 2.0 * RAMP)","(JUMP_PER_TICK_RAD / FILTER_DT_MAX_S - 0.0 * RAMP)"),
"23-can-stop-at-the-whole-budget":(E+"tube.rs","<= f.limits.budget * (1.0 + BUDGET_EQUALITY)","<= crate::tag_grid::A_G * (1.0 + BUDGET_EQUALITY)"),
"24-end-speed-of-the-longest-frame-not-checked":(E+"crank_check.rs","            || at.too_fast(&q, map)\n",""),
"25-target-beyond-the-cone-is-taken":(E+"tube.rs","if region.dist(target) > SAME_MM || !inside(&f.x) {","if !inside(&f.x) {"),
"26-age-restarts-when-out-of-reach":(E+"tube.rs","        self.outside = false;\n        self.direct = false;\n    }","        self.outside = false;\n        self.direct = false;\n        self.aimed_rx_s = f64::NAN;\n    }"),
"27-changed-gains-taken-while-moving":(E+"tick/stream.rs","                && !self.pose_filter.is_moving()\n",""),
"28-stop-by-way-outside":(E+"tube.rs","        .take_while(|(x, _)| inside(x))\n        .find_map(|(x, stopped)| stopped.then_some(x))","        .find_map(|(x, stopped)| stopped.then_some(x))\n        .filter(|x| inside(x))"),
}
if __name__=="__main__":
    w=S/f"mut{sys.argv[1]}"
    names=[n for n in M if any(n.startswith(a) for a in sys.argv[2:])] or list(M)[int(sys.argv[1])::4]
    for n in (["base"] if sys.argv[2:]==["base"] else names):
        t=time.time()
        if n!="base":
            f,a,b=M[n]; p=w/"rtcore"/f; src=(R/f).read_text()
            assert src.count(a)==1,(n,src.count(a)); p.write_text(src.replace(a,b))
        r=subprocess.run(["cargo","test","--release","-p","sp2-core"],env={**__import__("os").environ,"CARGO_PROFILE_RELEASE_DEBUG_ASSERTIONS":"true"},cwd=w/"rtcore",capture_output=True,text=True)
        o=r.stdout+r.stderr
        failed=sorted(set(re.findall(r"^test (\S+)(?: - should panic)? \.\.\. FAILED",o,re.M)))
        print(f"{n}: {'LIVED' if r.returncode==0 else 'killed' if failed else 'BUILD? '+o[-600:]} {time.time()-t:.0f}s {failed[:6]}",flush=True)
        if n!="base": p.write_text(src)
