"""The real machine's control path does not load a simulator: importing what runs a real or emulated machine (the host's tick loop, the
legs daemon, the G474 link) leaves MuJoCo and coal (the collision library) unimported. The sim and the real machine share the control
code through its interface (host/machine.py `Machine`), not through the physics engine (acceptance 1: control core decoupled from I/O and sim)."""

import subprocess
import sys
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent
MODULES = ("host.served.realrun", "host.served.realmachine", "host.host", "host.deployinfo", "core.paths", "host.cal.calstore", "host.cal.calhist", "host.cal.calib", "host.cal.rezero", "host.served.realrecord",
           "host.cranklevel.rigengine", "host.cranklevel.rigverbs", "host.cal.calwrites", "host.cal.calreads", "host.cal.calhandlers", "host.rangeverb", "host.served.realdiag", "host.absent", "host.link.relink", "host.cal.boardrec", "host.cal.boardrun", "host.served.realmove", "host.served.realscripts", "host.streamverb", "host.served.realstream", "host.served.realdrive", "host.served.realstops", "host.served.realcmd", "host.served.realsession", "host.tapes.tape", "host.tapes.tapeout", "host.tapes.tapestat", "host.cal.skipmonitor", "host.cal.skipapply", "host.camera.visionwork", "host.cal.skiprule", "host.cal.stills", "source.provenance", "source.assetsfresh", "host.timing")  # host.hostframe, host.served.reallive, host.served.realframe, host.served.realbuild are not here: plan -> dynamics (closure; SD10, 13 §C, "host.served.reallive", "host.served.realframe", "host.served.realbuild", "host.shadow.feed", "host.shadow.wiretap", "host.shadow.events", "host.shadow.metrics")


def test_the_real_machines_modules_import_without_mujoco_or_coal():
    code = ("import importlib, sys\n"
            f"for m in {MODULES!r}: importlib.import_module(m)\n"
            "print(sorted(m for m in ('mujoco', 'coal') if m in sys.modules))")
    r = subprocess.run([sys.executable, "-I", "-c", "import sys; sys.path.insert(0, %r)\n%s" % (str(ROOT), code)],
                       capture_output=True, text=True, cwd=ROOT)
    assert r.returncode == 0, r.stderr[-800:]
    assert r.stdout.strip() == "[]", f"a simulator was imported by the real path: {r.stdout.strip()}"


def test_the_real_hubs_freshness_judge_loads_no_simulator():
    """deployinfo.assets() (the hub's state page) judges the built assets in a fresh process: the three checks and the provenance's
    terms run without MuJoCo or coal (source/assetsfresh.py is the one judge; its terms come from host/timing.py and space/terms.py)."""
    # terms_now is called here too: the judge's terms are asked for even when web/assets lacks the files (the check would pass
    # vacuously then), so the timing module's import is what proves the terms ran.
    code = ("import sys\nfrom source import provenance\nfrom host import deployinfo\n"
            "terms = provenance.terms_now('delivery.json') is not None\ndeployinfo.assets()\n"
            "print(terms, 'host.timing' in sys.modules, sorted(m for m in ('mujoco', 'coal') if m in sys.modules))")
    r = subprocess.run([sys.executable, "-I", "-c", "import sys; sys.path.insert(0, %r)\n%s" % (str(ROOT), code)],
                       capture_output=True, text=True, cwd=ROOT)
    assert r.returncode == 0, r.stderr[-800:]
    assert r.stdout.strip() == "True True []", f"the real hub's judge: terms, host.timing, simulators = {r.stdout.strip()}"


def test_the_ball_still_builds_its_mujoco_body_when_asked():
    import mujoco

    from plant.ball import BALLS, add_ball

    spec = mujoco.MjSpec()
    add_ball(spec, BALLS["golf"])
    assert spec.compile().nbody == 2  # world + ball
