//! The daemon's own engine (sp2-core ControlEngine, this checkout's) as a filter on stdin/stdout, for review-scripts/rvbench.py: what stands between the
//! law and the drives on the machine. It is built and ticked as rtcore/crates/sp2-core/tests/tube_region.rs `Bench` does.
//!
//! First line in: `home[3] pivot[3] cap_deg`. Then per tick: `fresh pose[6] dt` (fresh 1: a new target, good for 50 ms, POSE_TTL_S;
//! dt: s since the tick before). Out: the pose
//! commanded and the count of tube exits. The legs are the ones of rtcore/testdata/balance_stream.json.

use std::io::{BufRead, Write};

use sp2_core::LEGS;
use sp2_core::engine::{ControlEngine, EngineCmd, StatusSnapshot, TickInput, TiltRegion};
use sp2_core::kin::{CrankIK, LegGeom};
use sp2_core::wire::{BoardState, DriveState, QOK_ALL};

const DT: f64 = 1.0 / 800.0;

fn vec3(v: &serde_json::Value) -> [f64; 3] {
    std::array::from_fn(|i| v[i].as_f64().unwrap())
}

fn status(seq: u16, state: BoardState, t: f64, q: [f64; LEGS]) -> StatusSnapshot {
    StatusSnapshot {
        seq,
        board_state: state,
        drives: [if state == BoardState::On { DriveState::On } else { DriveState::Off }; LEGS],
        clearable: true,
        now_s: t,
        off_s: 0.0,
        t_s: [t; LEGS],
        q_rad: q,
        qok: QOK_ALL,
        tgt: seq,
        ack: seq,
        cfg: 1,
        fw: 1,
        back_mask: None,
    }
}

fn main() {
    let doc: serde_json::Value =
        serde_json::from_str(include_str!("../../../rtcore/testdata/balance_stream.json")).unwrap();
    let legs = std::array::from_fn(|i| {
        let g = &doc["legs"][i];
        LegGeom {
            upper: vec3(&g["upper"]),
            pivot: vec3(&g["pivot"]),
            e1: vec3(&g["e1"]),
            e2: vec3(&g["e2"]),
            w: vec3(&g["w"]),
            c: g["c"].as_f64().unwrap(),
            rod: g["rod"].as_f64().unwrap(),
        }
    });
    let ik = CrankIK::new(vec3(&doc["center"]), legs);
    let mut lines = std::io::stdin().lock().lines();
    let nums = |s: String| -> Vec<f64> { s.split_whitespace().map(|x| x.parse().unwrap()).collect() };
    let h = nums(lines.next().unwrap().unwrap());
    let region = TiltRegion::new([h[0], h[1], h[2]], [h[3], h[4], h[5]], h[6]).unwrap();
    let home = [h[0], h[1], h[2], 0.0, 0.0, 0.0];
    let mut q = ik.solve(&home, None, None).unwrap();
    let mut eng = ControlEngine::new(ik, None, 800.0, 200e-6, 1.0, 64);
    let (mut t, mut seq) = (0.0, 0u16);
    let mut out = std::io::stdout().lock();
    let mut tick = |eng: &mut ControlEngine, t: &mut f64, dt: f64, state: BoardState| {
        *t += dt;
        let o = eng.step(TickInput {
            t: *t,
            link_t: *t,
            link_up: true,
            status: Some(status(seq, state, *t, q)),
            emergency_stop: false,
        });
        seq = seq.wrapping_add(1);
        assert!(o.tripped.is_none(), "tripped: {:?}", o.tripped);
        if let Some(sent) = o.send_q {
            q = sent;
        }
        o.tube_exits
    };
    for s in [BoardState::Off, BoardState::Off, BoardState::On, BoardState::On] {
        tick(&mut eng, &mut t, DT, s);
    }
    assert!(eng.apply_cmd(EngineCmd::StreamRegion(Some(region))));
    for line in lines {
        let x = nums(line.unwrap());
        if x[0] > 0.5 {
            let pose = std::array::from_fn(|i| x[i + 1]);
            assert!(eng.apply_cmd(EngineCmd::SetPoseTarget { pose, expires_at: t + 0.05 }));
        }
        let exits = tick(&mut eng, &mut t, x[7], BoardState::On);
        let p = eng.setpoint;
        writeln!(out, "{} {} {} {} {} {} {exits}", p[0], p[1], p[2], p[3], p[4], p[5]).unwrap();
        out.flush().unwrap();
    }
}
