"""Faults in the changed lines, one at a time, each against all of sp2-core's tests. python mut_region.py WORKER (0-3)"""
import json,os,re,subprocess,sys,time
from pathlib import Path
w=int(sys.argv[1]); R=Path(f"/home/user/rb/mut{w}/rtcore"); E="crates/sp2-core/src/engine/"
T=E+"tick.rs"; S=E+"tick/stream.rs"; U=E+"tube.rs"
STOP="                self.trim.frozen = true;\n                self.stream.region = None;"
M=[
("stop-keeps-the-cone",T,STOP,"                self.trim.frozen = true;"),
("hold-keeps-the-cone",T,"            EngineCmd::Hold => {\n                self.stream.region = None;","            EngineCmd::Hold => {"),
("planned-move-keeps-the-cone",T,"                self.stream.expired = false;\n                self.stream.region = None;","                self.stream.expired = false;"),
("board-never-noted",T,"        self.note_board(board);\n",""),
("drives-off-keeps-the-cone",S,"        if board.is_some_and(|b| b != BoardState::On) {\n            self.stream.region = None;\n        }\n","        let _ = board;\n"),
("no-status-ends-the-cone",S,"board.is_some_and(|b| b != BoardState::On)","board != Some(BoardState::On)"),
("only-off-ends-it",S,"board.is_some_and(|b| b != BoardState::On)","board.is_some_and(|b| b == BoardState::Off)"),
("missing-read-ends-the-cone",T,"        self.note_board(board);\n","        self.note_board(if is_on { board } else { Some(BoardState::Off) });\n"),
("word-ignored",T,"                self.stream.region = region;\n","                let _ = region;\n"),
("none-does-not-replace",T,"                self.stream.region = region;\n","                self.stream.region = region.or(self.stream.region);\n"),
("word-taken-once",S,"        let region = self.stream.region;\n","        let region = self.stream.region.take();\n"),
("expiry-ends-the-cone",S,"            self.stream.expired = true;\n","            self.stream.expired = true;\n            self.stream.region = None;\n"),
("new-word-changes-coordinates-in-motion",S,"                && !self.pose_filter.is_moving()\n",""),
("new-word-with-corners-ahead",S,"                && self.tube.caught_up())","                )"),
("new-word-never-taken-at-rest",S,"            || (region != self.tube.region()\n","            || (region != self.tube.region() && false\n"),
("old-cone-stays-in-force",U,"self.in_force = region.is_some() && region == self.region;","let _ = region; self.in_force = self.region.is_some();"),
("another-cone-taken-for-this",U,"self.in_force = region.is_some() && region == self.region;","self.in_force = region.is_some();"),
("under-way-never-certified",S,"            self.tube.certify(region);","            let _ = region;"),
("last-gains-kept",S,"            self.pose_filter\n                .follow_with(region.and_then(|r| r.gains(&self.ik)));","            if region.is_some() {\n                self.pose_filter.follow_with(region.and_then(|r| r.gains(&self.ik)));\n            }"),
("cone-gains-not-taken",S,"                .follow_with(region.and_then(|r| r.gains(&self.ik)));","                .follow_with(None);"),
("filter-not-reset-with-the-cone",S,"            self.pose_filter.reset(self.tube.coords(&self.setpoint));\n            self.pose_filter\n","            self.pose_filter\n"),
("brake-is-not-under-way",S,"            ControlMode::PoseStream { .. } | ControlMode::PoseBrake\n","            ControlMode::PoseStream { .. }\n"),
("rx-time-not-kept",S,"        self.stream.rx_s = self.last_t;\n",""),
("expired-flag-stays",S,"    pub(super) fn take_stream(&mut self) {\n        self.stream.expired = false;\n","    pub(super) fn take_stream(&mut self) {\n"),
]
M=[("none",T,"","")]*(w==0)+M[w::4]
for name,f,a,b in M:
    p=R/f; src=p.read_text(); assert not a or src.count(a)==1,(name,src.count(a)); p.write_text(src.replace(a,b) if a else src); t=time.time()
    try:
        env={**os.environ,"CARGO_PROFILE_RELEASE_DEBUG_ASSERTIONS":"true","RUSTFLAGS":"-Awarnings"}
        near=["--lib",*(x for t in ("region_ends","tube_region","tube_follow","command_age","pose_filter_brake") for x in ("--test",t))]
        for scope in (near,[]):
            o=subprocess.run(["cargo","test","--release","-p","sp2-core","--no-fail-fast","-j1",*scope,"--","--test-threads=1"],cwd=R,env=env,capture_output=True,text=True)
            x=o.stdout+o.stderr; red=sorted(set(re.findall(r"^test (\S+).*FAILED",x,re.M)))
            if o.returncode: break
        print(f"{name}: {'LIVED' if not o.returncode else 'caught' if red else 'BUILD '+x[-200:]} {time.time()-t:.0f}s {len(red)} {red}",flush=True)
    finally: p.write_text(src)
