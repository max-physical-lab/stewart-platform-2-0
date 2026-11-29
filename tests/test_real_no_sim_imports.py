"""The real machine's control path does not load a simulator: importing what runs a real or emulated machine (the host's tick loop, the
legs daemon, the G474 link) leaves MuJoCo and coal (the collision library) unimported. The sim and the real machine share the control
code through its interface (host/machine.py `Machine`), not through the physics engine (acceptance 1: control core decoupled from I/O and sim)."""

import subprocess
import sys
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent
MODULES = ("host.realrun", "host.realmachine", "host.host", "host.deployinfo", "host.paths", "host.calstore", "host.calhist", "host.calib", "host.rezero", "host.realrecord",
           "host.rigengine", "host.rigverbs", "host.calwrites", "host.calreads", "host.calhandlers", "host.rangeverb", "host.realdiag", "host.absent", "host.relink", "host.boardrec", "ident.boardrun", "host.realmove", "host.realscripts", "host.streamverb", "host.realstream", "host.budgettable", "host.realdrive", "host.realstops", "host.realcmd", "host.realsession", "host.tape", "host.tapeout", "host.tapestat", "host.skipmonitor", "host.skipapply", "host.visionwork", "ident.skiprule", "ident.stills", "host.budgettable", "source.provenance")  # host.hostframe, host.reallive, host.realframe, host.realrig are not here: plan -> dynamics (closure; SD10, 13 §C, "host.reallive", "host.realframe", "host.realrig", "host.shadow.feed", "host.shadow.wiretap", "host.shadow.events", "host.shadow.metrics")


def test_the_real_machines_modules_import_without_mujoco_or_coal():
    code = ("import importlib, sys\n"
            f"for m in {MODULES!r}: importlib.import_module(m)\n"
            "print(sorted(m for m in ('mujoco', 'coal') if m in sys.modules))")
    r = subprocess.run([sys.executable, "-I", "-c", "import sys; sys.path.insert(0, %r)\n%s" % (str(ROOT), code)],
                       capture_output=True, text=True, cwd=ROOT)
    assert r.returncode == 0, r.stderr[-800:]
    assert r.stdout.strip() == "[]", f"a simulator was imported by the real path: {r.stdout.strip()}"


def test_the_ball_still_builds_its_mujoco_body_when_asked():
    import mujoco

    from balance.ball import BALLS, add_ball

    spec = mujoco.MjSpec()
    add_ball(spec, BALLS["golf"])
    assert spec.compile().nbody == 2  # world + ball
