"""Planted faults: each applied alone, the tests that should see it run, the file put back. Exit 0: every one was caught and the control was green."""
import os, re, subprocess as sp, sys
SA="host/served/stopadmission.py"; RT="host/served/rtrun.py"; MG="host/session/modegate.py"; RC="host/served/realcmd.py"; LA="host/safety/ladder.py"; RS="rtcore/crates/sp2-core/src/engine/trim.rs"
STOP="real_stop_batch real_stop_epoch real_stop_modes stop_admission_commit stop_admission_latency stop_hung_camd stop_install_window stop_lock_order stop_never_lost stop_queue_start stop_rests stop_scenarios stop_sends_trim_freeze stop_trim_freeze stop_trim_freeze_writes stop_zero_consistency stopnote stopnote_busy".split()
F={
 "control-stop":("nothing planted",SA,"","",STOP),
 "no-freeze":("a Stop does not tell the daemon to freeze",SA,"                self._trim.freeze_trim()\n","                pass\n",STOP),
 "no-latch":("the freeze latch is not put up",RT,"        self._freeze_latch = True\n","        self._freeze_latch = False\n",STOP+["plate_pose_history"]),
 "no-count":("a Stop does not bump its count",SA,"                self.epoch += 1\n","",STOP),
 "no-token":("a Stop takes no token",SA,"                self.epoch += 1\n                self.tokens += 1\n","                self.epoch += 1\n",STOP),
 "follow-first":("Stop still closes Follow, before its count",SA,"                self.epoch += 1\n","                self._trim.close_follow()\n                self.epoch += 1\n",STOP),
 "follow-last":("Stop still closes Follow, after its count and token",SA,"                self.epoch += 1\n                self.tokens += 1\n","                self.epoch += 1\n                self.tokens += 1\n                self._trim.close_follow()\n",STOP),
 "follow-run":("the Stop's run still turns Follow off on the camera",SA,"        session = self._live.session  # None","        self._live.vision.set_follow(False)\n        session = self._live.session  # None",STOP),
 "control-rest":("nothing planted",MG,"","",["modegate","modegate_reads","script_verb","trialmeter","trial_finish","realmodes","realmodes_plan"]),
 "no-camera":("a hub without a camera may run Balance",MG,'snap.camera not in ("live", "idle", "opening")','snap.camera not in ("live", "idle", "opening", "none")',["modegate","modegate_reads"]),
 "old-pause":("an older client's pause starts a run",RC,'if (action := msg.get("action")) is not None:','if (action := msg.get("action")) == "":',["script_verb"]),
 "ended":("a trial that was stopped can pass",LA,'s["ended"] == "done"),','True),',["trialmeter","trial_finish","realmodes","realmodes_plan"]),
 "judge-unguarded":("an error while a trial is judged leaves the finish thread","host/served/realmodes.py","    except Exception as e:  # noqa: BLE001 a trial that cannot be judged","    except ZeroDivisionError as e:  # noqa: BLE001 a trial that cannot be judged",["trial_finish"]),
 "rust":("the daemon answers the freeze and does not freeze",RS,"        self.trim.freeze();\n        true","        true",None),
}
out=os.environ["OUT"]; env={**os.environ,"SP2_NO_JOBDESK":"cloud session: no jobdesk"}; bad=[]
for k in sys.argv[1:]:
    why,p,a,b,tests=F[k]; t=open(p).read()
    if a:
        assert t.count(a)==1,(k,t.count(a)); open(p,"w").write(t.replace(a,b))
    c=["sh","tools/rust-test.sh","-p","sp2-core","--test","freeze_trim"] if tests is None else ["uv","run","pytest","-q","-p","no:cacheprovider","-m","not timing",*[f"tests/test_{x}.py" for x in tests]]
    with open(f"{out}/{k}.txt","w") as fh: rc=sp.run(c,stdout=fh,stderr=sp.STDOUT,env=env).returncode
    open(p,"w").write(t); txt=open(f"{out}/{k}.txt").read()
    names=sorted({re.sub(r" - .*","",l.strip()) for l in txt.splitlines() if l.startswith("FAILED ") or l.startswith("ERROR ") or l.rstrip().endswith("... FAILED") or "error[" in l})
    ok=(rc==0) if k.startswith("control") else (rc==1 or (tests is None and rc==101)) and bool(names)
    print(k,"|",why,"| rc",rc,"|","GREEN" if rc==0 else f"{len(names)} red",flush=True); [print("   ",n) for n in names[:12]]; print("   ",txt.strip().splitlines()[-1][:200],flush=True)
    if not ok: bad.append(k)
print("NOT AS WANTED" if bad else "ALL AS WANTED",bad); sys.exit(1 if bad else 0)
