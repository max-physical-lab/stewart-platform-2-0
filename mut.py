"""One planted fault: apply, commit (the daemon's build refuses a dirty rtcore/), run what should see it, say what went red. Exit 0: caught."""
import os, subprocess as sp, sys
IR="rtcore/crates/sp2-daemon/src/imu_range.rs"; SI="rtcore/crates/sp2-daemon/src/serial_io.rs"; IMU="rtcore/crates/sp2-core/src/imu.rs"; OTA="host/machine/espota.py"
F={
 "a":("the silence rule removed",IR,"let running = self.confirmed && now - self.sample_at < RETRY_S;","let running = self.confirmed;"),
 "b":("the rate not asked for",IR,"for line in [RANGE_COMMAND, RATE_COMMAND] {","for line in [RANGE_COMMAND] {"),
 "c":("asked every 20 ms",IR,"pub const RETRY_S: f64 = 2.0;","pub const RETRY_S: f64 = 0.02;"),
 "d":("the ask waits for its REPLY",SI,"""            fail_pending(&mut st.pending, &mut ch.event_tx, &why);
            return Ended::Lost(why);
        }
        // On the board's time""","""            fail_pending(&mut st.pending, &mut ch.event_tx, &why);
            return Ended::Lost(why);
        }
        if imu_range.asked_now(now) {
            st.pending.insert(*seq, (crate::serial_handshake::ReplyTo::Steady, now + 0.5));
        }
        // On the board's time"""),
 "e":("samples not counted",IR,"Some(ImuLine::Sample { .. }) => self.sample_at = now,","Some(ImuLine::Sample { .. }) => {}"),
 "f":("another rate",IMU,'"imu 200"','"imu 100"'),
 "g":("any range accepted",IR,"self.confirmed = dps == GYRO_FULL_SCALE_DPS","self.confirmed = dps > 0"),
 "h":("a restart not asked at once",IR,"""                self.confirmed = false;
                self.asked_at = f64::NEG_INFINITY;""","""                self.confirmed = false;"""),
 "j":("an answer from before the silence counts",IR,"""            self.confirmed = false;
        }
        due""","""        }
        due"""),
 "k":("the window does not ask for unknown ranges","host/calrun/imuwindow.py","""    if espaux.stream_ranges(machine) is None:
        machine.esp(IM.RANGE.command)
""",""),
 "l":("sense shows a sample of any age","host/served/realsense.py",'row["age"] <= FRESH_S and ',""),
 "i":("the update takes the first line heard for its answer",OTA,'if x["text"].startswith(want):',"if True:"),
}
k=sys.argv[1]; why,p,a,b=F[k]; out=os.environ["OUT"]
t=open(p).read(); assert t.count(a)==1,(t.count(a),a); open(p,"w").write(t.replace(a,b))
if k=="d":
    t=open(IR).read(); m="    /// Whether to ask at time `now`"; assert t.count(m)==1
    open(IR,"w").write(t.replace(m,"    /// Planted.\n    pub fn asked_now(&self, now: f64) -> bool {\n        self.asked_at == now\n    }\n\n"+m))
sp.run(["git","-c","core.hooksPath=/dev/null","-c","user.name=x","-c","user.email=x@x","commit","-qam","planted "+k],check=True)
env={**os.environ,"SP2_NO_JOBDESK":"cloud session: no jobdesk"}
runs={"unit":["sh","tools/rust-test.sh","-p","sp2-daemon","--lib","imu_range"],"e2e":["sh","tools/rust-test.sh","-p","sp2-daemon","--test","daemon_e2e","a_connected_daemon"],
      "alarm":["sh","tools/test-one.sh","tests/test_gyro_alarm_emu.py"],"update":["sh","tools/test-one.sh","tests/test_espota.py"]}
if k=="i": runs={"update":runs["update"]}
if k in "kl": runs={"window":["sh","tools/test-one.sh","tests/test_imu_stream_share.py"]}
red=[]
for n,c in runs.items():
    with open(f"{out}/{k}-{n}.txt","w") as fh: rc=sp.run(c,stdout=fh,stderr=sp.STDOUT,env=env).returncode
    txt=open(f"{out}/{k}-{n}.txt").read()
    names=sorted({l.strip() for l in txt.splitlines() if l.startswith("FAILED ") or l.rstrip().endswith("... FAILED") or "error[" in l or l.startswith("E   ")})
    print(k,why,"|",n,"rc",rc,"|",*names[:8],sep="  ",flush=True)
    if "error[E" in txt or "could not compile" in txt: sys.exit("DOES NOT BUILD "+k)
    if rc: red.append(n)
print("CAUGHT by" if red else "SURVIVED",k,why,red)
sys.exit(0 if red else 1)
