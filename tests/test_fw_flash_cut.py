"""A flash survives its caller (#954): tools/fw-flash.sh and firmware/g474/flash.sh against stand-ins for uv, launchctl, pgrep, dfu-util and the flasher. A caller whose process group is killed, a closed
pipe and a SIGTERM leave the write to finish and the hub to start; a worker that was itself cut leaves the image's name, and the next run (no argument) writes it again and starts the hub."""

from host.session.holding import HOLDS as holding
from hwc.serve.control import holdrecord
import hashlib
import os
import signal
import stat
import struct
import subprocess
import sys
import time
from pathlib import Path

import pytest

from hwc.client import keeper as hwc_keeper


from firmware.g474 import target

from tests.allowance import allowed
from tests.test_hold_takeover import REFUSED, Hub, keep  # noqa: F401 (the fixture)

ROOT = Path(__file__).resolve().parents[1]
FW_ID = "0x9902286B"


def _firmware_image(path: Path, content: bytes = b"test firmware") -> Path:
    path.write_bytes(content)
    path.with_suffix(".bin.fw_id").write_text(f"{FW_ID} {hashlib.sha256(content).hexdigest()}\n")
    return path


def _stub(d: Path, name: str, body: str) -> None:
    p = d / name
    p.write_text("#!/bin/sh\n" + body)
    p.chmod(p.stat().st_mode | stat.S_IEXEC)


STEWART = struct.pack("<I", 0x20020000) + b"G474 controller\0"  # what firmware/g474/target.py knows an image by
TWO_AXIS = struct.pack("<I", 0x20008000) + b"Two-axis controller\0"
# a stand-in dfu-util's answer to target.py's size read: 512 KB, as the DRG ST-10's chip
SIZE = 'case "$*" in *-U*) for f in "$@"; do :; done; printf "\\000\\002" > "$f"; exit 0 ;; esac\n'


def _until(cond, timeout: float = 40.0) -> bool:
    end = time.monotonic() + timeout
    while time.monotonic() < end:
        if cond():
            return True
        time.sleep(0.1)
    return cond()


def _rig(tmp_path: Path, flasher_body: str, loaded: bool = True):
    bindir, log = tmp_path / "bin", tmp_path / "calls.log"
    bindir.mkdir()
    _stub(
        bindir,
        "uv",
        f'echo "uv $*" >> {log}\ncase "$*" in *--full*) echo \'{{"motor": "on", "fault": null, "power": "off"}}\' ;; *) echo \'{{"state": {{"power": "off"}}}}\' ;; esac\n',
    )
    _stub(
        bindir, "launchctl", f'echo "launchctl $*" >> {log}\n[ "$1" != print ] || {"exit 0" if loaded else "exit 1"}\n'
    )
    _stub(bindir, "pgrep", "exit 1\n")
    flasher = tmp_path / "flasher.sh"
    flasher.write_text(flasher_body.replace("LOG", str(log)))
    state = tmp_path / "state"
    env = {
        **os.environ,
        "PATH": f"{bindir}:{os.environ['PATH']}",
        "SP2_FLASHER": str(flasher),
        "SP2_FLASH_POLL": "0",
        "HOME": str(tmp_path),
        "SP2_STATE_DIR": str(state),
    }
    return env, log, state / "fw-flash" / "pending"


def _calls(log: Path) -> list[str]:
    return log.read_text().splitlines() if log.exists() else []


def _staged_pin(calls: list[str], original: Path, fw_id: str = FW_ID) -> tuple[str, Path]:
    prefix = f"uv run --frozen --no-sync python -m host.cal.fwpin {fw_id} "
    (pin,) = [call for call in calls if call.startswith(prefix)]
    staged = Path(pin.removeprefix(prefix))
    assert staged != original and staged.name == original.name
    return pin, staged


def test_another_machines_image_is_refused_before_the_plate_moves(tmp_path):
    env, log, pend = _rig(tmp_path, 'echo "flash start" >> LOG\n')
    _stub(tmp_path / "bin", "uv", f'echo "uv $*" >> {log}\nshift 4\nexec {sys.executable} "$@"\n')
    img = _firmware_image(tmp_path / "fw.bin", TWO_AXIS)
    out = subprocess.run(["sh", "tools/fw-flash.sh", str(img)], env=env, cwd=ROOT, capture_output=True, text=True)
    assert out.returncode == 2 and "is the two_axis's" in out.stderr
    assert [c for c in _calls(log) if "target.py" not in c] == [] and not pend.exists()


def test_a_caller_whose_group_is_killed_mid_write_leaves_the_flash_and_the_hub_start_to_finish(tmp_path):
    env, log, pend = _rig(tmp_path, 'echo "flash start" >> LOG\nsleep 2\necho "flash done" >> LOG\n')
    img = _firmware_image(tmp_path / "fw.bin")
    caller = subprocess.Popen(
        ["sh", str(ROOT / "tools/fw-flash.sh"), str(img)],
        env=env,
        cwd=ROOT,
        stdout=subprocess.PIPE,
        stderr=subprocess.STDOUT,
        start_new_session=True,
    )
    assert _until(lambda: "flash start" in _calls(log))
    os.killpg(caller.pid, signal.SIGKILL)  # (what a cancelled job does to the group it started)
    caller.wait()
    assert _until(lambda: any(c.startswith("launchctl bootstrap") for c in _calls(log))), _calls(log)
    calls = _calls(log)
    assert "flash done" in calls and calls.index("flash done") < next(
        i for i, c in enumerate(calls) if c.startswith("launchctl bootstrap")
    )
    pin, _ = _staged_pin(calls, img)
    assert (
        calls.index("flash done")
        < calls.index(pin)
        < next(i for i, c in enumerate(calls) if c.startswith("launchctl bootstrap"))
    )
    assert _until(lambda: not pend.exists()), "the pending note stays only while the hub is stopped for a flash"


def test_a_cut_flash_is_finished_by_the_next_run_with_no_image_named(tmp_path):
    env, log, pend = _rig(
        tmp_path, 'echo "flash $*" >> LOG\necho "machine $SP2_BUILD_MACHINE" >> LOG\n', loaded=False
    )  # (the hub is not in launchd: the worker that stopped it was killed)
    env.pop("SP2_BUILD_MACHINE", None)
    img = _firmware_image(tmp_path / "img.bin")
    pend.parent.mkdir(parents=True)
    pend.write_text(f"{img}\n")
    p = subprocess.run(
        ["sh", str(ROOT / "tools/fw-flash.sh")],
        env=env,
        cwd=ROOT,
        capture_output=True,
        text=True,
        timeout=60,
        check=False,
    )
    calls = _calls(log)
    pin, staged = _staged_pin(calls, img)
    assert "machine stewart" in calls  # (the board in DFU is named for flash.sh)
    assert f"flash {staged}" in calls and any(c.startswith("launchctl bootstrap") for c in calls), (
        p.stdout,
        p.stderr,
        calls,
    )
    assert "finishing the cut flash" in p.stdout and p.returncode == 0 and not pend.exists()
    assert (
        calls.index(f"flash {staged}")
        < calls.index(pin)
        < next(i for i, c in enumerate(calls) if c.startswith("launchctl bootstrap"))
    )


@pytest.mark.parametrize("invalid", ["missing-sidecar", "stale-digest", "malformed-id", "missing-digest", "hash-error"])
def test_a_cut_flash_refuses_an_unverified_image_and_keeps_the_retry(tmp_path, invalid):
    env, log, pend = _rig(tmp_path, 'echo "flash $*" >> LOG\n', loaded=False)
    img = _firmware_image(tmp_path / "img.bin")
    sidecar = Path(f"{img}.fw_id")
    digest = hashlib.sha256(img.read_bytes()).hexdigest()
    if invalid == "missing-sidecar":
        sidecar.unlink()
    elif invalid == "stale-digest":
        img.write_bytes(b"replacement firmware")
    elif invalid == "malformed-id":
        sidecar.write_text(f"0xGGGGGGGG {digest}\n")
    elif invalid == "missing-digest":
        sidecar.write_text(f"{FW_ID}\n")
    elif invalid == "hash-error":
        _stub(tmp_path / "bin", "shasum", f'printf "%s\\n" "{digest}  -"\nexit 1\n')
    pend.parent.mkdir(parents=True)
    pend.write_text(f"{img}\n")
    cmd = ["sh", str(ROOT / "tools/fw-flash.sh")]

    refused = subprocess.run(cmd, env=env, cwd=ROOT, capture_output=True, text=True, timeout=60, check=False)
    assert _calls(log) == [], (refused.stdout, refused.stderr, _calls(log))
    assert refused.returncode == 2 and "no valid FW_ID" in refused.stdout + refused.stderr
    assert pend.read_text() == f"{img}\n"

    (tmp_path / "bin" / "shasum").unlink(missing_ok=True)
    if invalid == "stale-digest":
        img = _firmware_image(tmp_path / "known-good.bin")
        cmd.append(str(img))
    else:
        _firmware_image(img)
    recovered = subprocess.run(cmd, env=env, cwd=ROOT, capture_output=True, text=True, timeout=60, check=False)
    assert recovered.returncode == 0 and not pend.exists(), (recovered.stdout, recovered.stderr)
    calls = _calls(log)
    pin, staged = _staged_pin(calls, img)
    assert (
        calls.index(f"flash {staged}")
        < calls.index(pin)
        < next(i for i, c in enumerate(calls) if c.startswith("launchctl bootstrap"))
    )


def test_recovery_writes_and_pins_the_validated_bytes_even_if_the_build_is_replaced(tmp_path):
    written, pinned, restart = (tmp_path / name for name in ("written.bin", "pinned.bin", "restart"))
    env, log, pend = _rig(tmp_path, f'echo "flash $*" >> LOG\ncat "$1" > "{written}"\n', loaded=False)
    img = _firmware_image(tmp_path / "img.bin")
    original = img.read_bytes()
    replacement = b"replacement build"
    replacement_id = "0x12345678"
    digest = hashlib.sha256(replacement).hexdigest()
    pend.parent.mkdir(parents=True)
    pend.write_text(f"{img}\n")
    _stub(
        tmp_path / "bin",
        "launchctl",
        f'echo "launchctl $*" >> "{log}"\n'
        'case "$1" in\n'
        f'print) printf %s "{replacement.decode()}" > "{img}"; '
        f'printf "%s\\n" "{replacement_id} {digest}" > "{img}.fw_id"; exit 1 ;;\n'
        f'bootstrap) [ -f "{restart}" ] ;;\n'
        "esac\n",
    )
    _stub(
        tmp_path / "bin",
        "uv",
        f'echo "uv $*" >> "{log}"\n'
        'for image in "$@"; do :; done\n'
        f'case "$*" in\n*host.cal.fwpin*) cat "$image" > "{pinned}" ;;\n'
        '*) echo \'{"motor": "on", "fault": null}\' ;;\nesac\n',
    )
    cmd = ["sh", str(ROOT / "tools/fw-flash.sh")]
    interrupted = subprocess.run(cmd, env=env, cwd=ROOT, capture_output=True, text=True, timeout=60, check=False)
    assert interrupted.returncode == 1 and "did not start again" in interrupted.stdout
    assert pend.read_text() == f"{img}\n" and img.read_bytes() == replacement
    assert written.read_bytes() == pinned.read_bytes() == original
    calls = _calls(log)
    _, staged = _staged_pin(calls, img)
    assert f"flash {staged}" in calls and not staged.parent.exists()

    restart.touch()
    log.unlink()
    recovered = subprocess.run(cmd, env=env, cwd=ROOT, capture_output=True, text=True, timeout=60, check=False)
    assert recovered.returncode == 0 and not pend.exists(), (recovered.stdout, recovered.stderr)
    assert written.read_bytes() == pinned.read_bytes() == replacement
    calls = _calls(log)
    _, staged = _staged_pin(calls, img, replacement_id)
    assert f"flash {staged}" in calls and not staged.parent.exists()


def test_a_cut_flash_whose_image_is_gone_starts_the_hub_and_says_what_it_cannot_do(tmp_path):
    env, log, pend = _rig(tmp_path, 'echo "flash $*" >> LOG\n', loaded=False)
    pend.parent.mkdir(parents=True)
    pend.write_text(f"{tmp_path}/gone.bin\n")
    p = subprocess.run(
        ["sh", str(ROOT / "tools/fw-flash.sh")],
        env=env,
        cwd=ROOT,
        capture_output=True,
        text=True,
        timeout=60,
        check=False,
    )
    calls = _calls(log)
    assert not any(c.startswith("flash") for c in calls) and any(c.startswith("launchctl bootstrap") for c in calls)
    assert p.returncode == 1 and "image is gone" in p.stdout + p.stderr


def test_no_image_and_nothing_cut_is_a_usage_error(tmp_path):
    env, log, _ = _rig(tmp_path, "exit 0\n")
    p = subprocess.run(
        ["sh", str(ROOT / "tools/fw-flash.sh")],
        env=env,
        cwd=ROOT,
        capture_output=True,
        text=True,
        timeout=60,
        check=False,
    )
    assert p.returncode == 2 and "usage" in p.stderr and not _calls(log)


def test_the_dfu_write_survives_a_sigterm_to_its_group_and_a_closed_pipe(tmp_path):
    bindir, log = tmp_path / "bin", tmp_path / "dfu.log"
    bindir.mkdir()
    _stub(
        bindir,
        "dfu-util",
        SIZE
        + f'case "$1" in -l) echo "Found DFU: [0483:df11]" ;; *) echo start >> {log}; sleep 2; echo done >> {log}; echo "Download done." ;; esac\n',
    )
    img = tmp_path / "img.bin"
    img.write_bytes(STEWART)
    env = {**os.environ, "PATH": f"{bindir}:{os.environ['PATH']}", "SP2_BUILD_MACHINE": "stewart"}
    p = subprocess.Popen(
        ["sh", str(ROOT / "firmware/g474/flash.sh"), "--no-port-wait", str(img)],
        env=env,
        stdout=subprocess.PIPE,
        stderr=subprocess.STDOUT,
        start_new_session=True,
    )
    assert _until(lambda: log.exists() and "start" in log.read_text())
    os.killpg(p.pid, signal.SIGTERM)
    assert p.stdout is not None
    p.stdout.close()
    assert _until(lambda: "done" in log.read_text()), log.read_text()
    p.wait(timeout=30)


# dfu-util 0.11's lines for a good write, as felix's flash logs hold them (~/sp2-state/fw-flash/last.log, 2026-12-14): every recorded write ends in the get_status
# error `:leave` brings. No log holds the exit status (flash.sh dropped it) or a failed write: 74 is sysexits EX_IOERR, assumed, and the failed case is the same
# transcript cut before the write.
IDLE = "DFU state(2) = dfuIDLE, status(0) = No error condition is present"
WRITTEN = [IDLE, "Download done.", "File downloaded successfully"]
LEAVE_ERROR = "dfu-util: Error during download get_status"


@pytest.mark.parametrize(
    ("lines", "rc", "status"),
    [(WRITTEN, 0, 0), ([*WRITTEN, LEAVE_ERROR], 74, 0), ([IDLE], 74, 1)],
    ids=["written", "written-then-leave-error", "not-written"],
)
def test_the_write_is_judged_by_dfu_utils_status_or_its_success_line(tmp_path, lines, rc, status):
    """(#1089) a failed write used to read as a flash: the status was dropped."""
    bindir = tmp_path / "bin"
    bindir.mkdir()
    said = " ".join(f"'{line}'" for line in lines)
    _stub(
        bindir,
        "dfu-util",
        SIZE + f'case "$1" in -l) echo "Found DFU: [0483:df11]" ;; *) printf \'%s\\n\' {said}; exit {rc} ;; esac\n',
    )
    img = tmp_path / "img.bin"
    img.write_bytes(STEWART)
    env = {**os.environ, "PATH": f"{bindir}:{os.environ['PATH']}", "SP2_BUILD_MACHINE": "stewart"}
    p = subprocess.run(
        ["sh", str(ROOT / "firmware/g474/flash.sh"), "--no-port-wait", str(img)],
        env=env,
        capture_output=True,
        text=True,
        timeout=60,
        check=False,
    )
    assert p.returncode == status, (p.stdout, p.stderr)
    assert ("written: no serial port awaited" in p.stdout) == (status == 0) and ("dfu-util failed" in p.stderr) == (
        status != 0
    ), (p.stdout, p.stderr)


@pytest.mark.parametrize(
    ("image", "named", "kb", "die", "says"),
    [
        (b"x", "stewart", 512, 0, "not a controller image"),
        (TWO_AXIS, "stewart", 512, 0, "is the two_axis's"),
        (STEWART, "", 512, 0, "does not say which it is"),
        (STEWART, "stewart", 128, 0, "not a stewart board"),
        (TWO_AXIS + bytes(65536), "two_axis", 64, 0, "the chip has 64 KB"),
        (TWO_AXIS, "two_axis", 128, 0x469, "chip id 0x469"),
    ],
    ids=["no-image", "other-machine", "unnamed-in-dfu", "other-chip", "too-big", "other-die"],
)
def test_nothing_is_written_to_a_board_the_image_is_not_for(tmp_path, image, named, kb, die, says):
    bindir, log = tmp_path / "bin", tmp_path / "dfu.log"
    bindir.mkdir()
    size = f'printf "\\{kb & 0xFF:03o}\\{kb >> 8:03o}"'  # two bytes, little-endian
    _stub(
        bindir,
        "dfu-util",
        f'case "$*" in -l) echo "Found DFU: [0483:df11]" ;; *-U*) for f in "$@"; do :; done; {size} > "$f" ;; *) echo written >> {log} ;; esac\n',
    )
    if die:  # the IDCODE read's four bytes, little-endian; without it the ROM refuses that read
        body = f'for f in "$@"; do :; done; printf "\\{die & 0xFF:03o}\\{die >> 8:03o}\\000\\000" > "$f"; exit 0'
        stub = (bindir / "dfu-util").read_text().replace("\n", f'\ncase "$*" in *0xE0042000*) {body} ;; esac\n', 1)
        (bindir / "dfu-util").write_text(stub)
    img = tmp_path / "img.bin"
    img.write_bytes(image)
    env = {**os.environ, "PATH": f"{bindir}:{os.environ['PATH']}", "SP2_BUILD_MACHINE": named}
    p = subprocess.run(
        ["sh", str(ROOT / "firmware/g474/flash.sh"), "--no-port-wait", str(img)],
        env=env,
        capture_output=True,
        text=True,
        timeout=60,
        check=False,
    )
    assert p.returncode != 0 and says in p.stderr and not _calls(log), (p.stdout, p.stderr, _calls(log))


def test_the_port_is_picked_by_the_boards_product_string_never_by_its_place():
    ports = [("/dev/cu.usbmodem1", "canable gs_usb"), ("/dev/cu.usbmodem2", "G474 controller")]
    assert target.pick_port("stewart", ports) == "/dev/cu.usbmodem2" and target.pick_port("two_axis", ports) == ""


@pytest.mark.parametrize("returns", [True, False], ids=["its-port-returns", "only-another-port-returns"])
def test_flash_sh_tells_the_right_port_to_go_to_dfu_and_waits_for_the_right_one(tmp_path, returns):
    bindir, ports, mine, other = (tmp_path / n for n in ("bin", "ports", "ttyACM2", "ttyACM1"))
    bindir.mkdir()
    fake = tmp_path / "py" / "serial" / "tools"
    fake.mkdir(parents=True)
    (fake.parent / "__init__.py").write_text("")
    (fake / "__init__.py").write_text("")
    (fake / "list_ports.py").write_text(
        "import types\ndef comports():\n"
        f"    lines = open({str(ports)!r}).read().splitlines()\n"
        "    return [types.SimpleNamespace(device=d, product=p, vid=0x0483, pid=0x5740) for d, p in (ln.split('=') for ln in lines)]\n"
    )
    ports.write_text(f"{other}=canable gs_usb\n{mine}=G474 controller\n")
    other.touch()
    mine.touch()
    after = "" if returns else f"echo '{other}=canable gs_usb' > {ports}"
    _stub(
        bindir,
        "dfu-util",
        SIZE
        + f'case "$1" in -l) [ ! -s {mine} ] || echo "Found DFU: [0483:df11]" ;; *) echo "Download done."; {after} ;; esac\n',
    )
    img = tmp_path / "img.bin"
    img.write_bytes(STEWART)
    env = {**os.environ, "PATH": f"{bindir}:{os.environ['PATH']}", "PYTHONPATH": str(tmp_path / "py")}
    p = subprocess.run(
        ["sh", str(ROOT / "firmware/g474/flash.sh"), str(img)],
        env=env,
        capture_output=True,
        text=True,
        timeout=60,
        check=False,
    )
    assert mine.read_text() == "DFU!\n" and other.read_text() == "", (p.stdout, p.stderr)
    assert (p.returncode == 0) == returns and (f"running: {mine}" in p.stdout) == returns, (p.stdout, p.stderr)


@pytest.mark.parametrize(
    ("image", "named", "layout", "written"),
    [
        (STEWART, "stewart", "", True),
        (TWO_AXIS, "two_axis", "", False),
        (STEWART, "stewart", "256*02Kg", True),
        (STEWART, "stewart", "64*02Kg", False),
        (TWO_AXIS, "two_axis", "64*02Kg", True),
        (TWO_AXIS, "two_axis", "256*02Kg", False),
    ],
)
def test_a_board_whose_size_register_does_not_read_is_judged_by_its_dfu_layout(tmp_path, image, named, layout, written):
    """With neither, the Stewart's board is still written (its recovery must not need a person); no other is."""
    bindir, log = tmp_path / "bin", tmp_path / "dfu.log"
    bindir.mkdir()
    name = f', alt=0, name="@Internal Flash   /0x08000000/{layout}"' if layout else ""
    _stub(
        bindir,
        "dfu-util",
        f"case \"$*\" in -l) echo 'Found DFU: [0483:df11]{name}' ;; *-U*) exit 74 ;; *) echo written >> {log}; echo 'Download done.' ;; esac\n",
    )
    img = tmp_path / "img.bin"
    img.write_bytes(image)
    env = {**os.environ, "PATH": f"{bindir}:{os.environ['PATH']}", "SP2_BUILD_MACHINE": named}
    p = subprocess.run(
        ["sh", str(ROOT / "firmware/g474/flash.sh"), "--no-port-wait", str(img)],
        env=env,
        capture_output=True,
        text=True,
        timeout=60,
        check=False,
    )
    assert (p.returncode == 0) == written == bool(_calls(log)), (p.stdout, p.stderr)


def test_first_contact_stops_at_a_protected_chip_and_at_a_board_the_watchdog_reset():
    target.check_open(b"\xaa\xf8")
    with pytest.raises(target.Refused, match="read protection"):
        target.check_open(b"\xbb\xf8")
    answer = b"frame\x00N x|reset=1\nM y\nP tick n=0 usb n=0 max=0 (cycles)"
    assert target.check_booted(answer, cold=True) == 1
    for bad in (answer.replace(b"reset=1", b"reset=3"), b"frames only"):
        with pytest.raises(target.Refused):
            target.check_booted(bad)
    with pytest.raises(target.Refused, match="did not lose power"):
        target.check_booted(answer.replace(b"usb n=0", b"usb n=2"), cold=True)


def test_the_option_area_is_as_long_as_the_boards_dfu_layout_says():
    listing = 'Found DFU: [0483:df11] alt=1, name="@Option Bytes   /0x1FFF7800/01*40Be", serial="x"'
    assert target.layout_bytes(listing, 1, target.OPTION_ADDR) == 40


def _drill(tmp_path: Path, good: bool = True):
    """bootdrill.sh on the real flash.sh, a board in DFU: the drill image's write fails, any other succeeds. -> (the run, what dfu-util was told to write)."""
    bindir, log = tmp_path / "bin", tmp_path / "dfu.log"
    bindir.mkdir()
    _stub(
        bindir,
        "dfu-util",
        SIZE + f'case "$1" in -l) echo "Found DFU: [0483:df11]" ;; *) for f in "$@"; do :; done; echo "$f" >> {log}; '
        f'case "$f" in *drill.bin) echo "{IDLE}"; exit 74 ;; *) echo "File downloaded successfully" ;; esac ;; esac\n',
    )
    drill, image = tmp_path / "drill.bin", tmp_path / "good.bin"
    drill.write_bytes(STEWART + b"drill")
    if good:
        image.write_bytes(STEWART)
    env = {
        **os.environ,
        "PATH": f"{bindir}:{os.environ['PATH']}",
        "HOME": str(tmp_path),
    }  # (HOME: no other dfu-util to fall back to)
    cmd = ["sh", str(ROOT / "firmware/g474/bootdrill.sh"), str(drill), str(image)]
    p = subprocess.run(cmd, env=env, capture_output=True, text=True, timeout=60, check=False)
    return p, [Path(line).name for line in _calls(log)]


def test_a_drill_image_that_did_not_write_ends_the_drill_and_the_good_one_is_written(tmp_path):
    p, written = _drill(
        tmp_path
    )  # (no serial port is awaited by name: a Mac with a board has one, one without has not)
    assert p.returncode == 1 and written == ["drill.bin", "good.bin"] and "PASS" not in p.stdout + p.stderr, (
        p.stdout,
        p.stderr,
        written,
    )


def test_the_drill_is_not_started_without_the_good_image(tmp_path):
    p, written = _drill(tmp_path, good=False)
    assert p.returncode == 1 and written == [] and "no such file" in p.stderr, (p.stdout, p.stderr, written)


@pytest.mark.parametrize("sig", [signal.SIGINT, signal.SIGTERM, signal.SIGHUP], ids=["int", "term", "hup"])
def test_a_drill_cut_between_the_two_flashes_writes_the_good_image_back(tmp_path, sig):
    """(#1128) a signal while the drill image is on the board left it there. flash.sh is a stub here: no port of this machine is ever written."""
    fw, bindir, log, back = tmp_path / "fw", tmp_path / "bin", tmp_path / "flash.log", tmp_path / "dfu-back"
    fw.mkdir()
    bindir.mkdir()
    (fw / "bootdrill.sh").write_text((ROOT / "firmware/g474/bootdrill.sh").read_text())
    (fw / "flash.sh").write_text(
        f'for f in "$@"; do :; done\nn=$(basename "$f")\necho "start $n" >> {log}\nsleep 1\necho "done $n" >> {log}\n'
    )
    _stub(
        bindir, "dfu-util", f'[ ! -e {back} ] || echo "Found DFU: [0483:df11]"\n'
    )  # the board is silent until the run is cut
    drill, image = tmp_path / "drill.bin", tmp_path / "good.bin"
    drill.write_text("drill")
    image.write_text("good")
    env = {**os.environ, "PATH": f"{bindir}:{os.environ['PATH']}", "HOME": str(tmp_path)}
    p = subprocess.Popen(
        ["sh", str(fw / "bootdrill.sh"), str(drill), str(image)],
        env=env,
        stdout=subprocess.PIPE,
        stderr=subprocess.STDOUT,
        start_new_session=True,
        preexec_fn=lambda: signal.signal(
            sig, signal.SIG_DFL
        ),  # (a background runner may hand down an ignored signal, which no shell can trap)
    )
    assert _until(lambda: log.exists() and "done drill.bin" in log.read_text())
    assert p.stdout is not None
    p.stdout.close()  # (the terminal is gone with the caller)
    os.killpg(p.pid, sig)
    back.touch()
    assert _until(lambda: "start good.bin" in log.read_text() or p.poll() is not None)
    if p.poll() is None:
        os.killpg(p.pid, sig)  # nor does a second one cut the write back
    assert p.wait(timeout=30) != 0
    assert "done good.bin" in log.read_text(), log.read_text()


@pytest.mark.parametrize("cut", [False, True], ids=["a-new-flash", "a-cut-flash"])
def test_a_job_that_lost_the_bench_to_a_person_flashes_nothing(tmp_path, monkeypatch, cut):
    """The hub that would refuse the job is about to be stopped, or is stopped already: the hold record says it (host/session/holding.py check)."""
    env, log, pend = _rig(tmp_path, 'echo "flash $*" >> LOG\n', loaded=not cut)
    _stub(
        tmp_path / "bin",
        "uv",
        f'echo "uv $*" >> {log}\n'
        f'case "$*" in *host.session.holding*) exec {sys.executable} -m host.session.holding check ;; esac\n'
        'echo \'{"motor": "on", "fault": null, "state": {"power": "off"}}\'\n',
    )
    record = pend.parents[1] / holdrecord.FILE
    holding.take(record, "job", "agent", "a flash")
    holding.take_over(record, "playground")
    env[holding.env] = "job"
    img = _firmware_image(tmp_path / "fw.bin")
    if cut:
        pend.parent.mkdir(parents=True)
        pend.write_text(f"{img}\n")
    cmd = ["sh", str(ROOT / "tools/fw-flash.sh"), *([] if cut else [str(img)])]
    lost = subprocess.run(cmd, env=env, cwd=ROOT, capture_output=True, text=True, timeout=60, check=False)
    assert lost.returncode == holdrecord.REFUSED and "a person (playground)" in lost.stdout, (lost.stdout, lost.stderr)
    assert not [c for c in _calls(log) if c.startswith(("flash", "launchctl boot"))] and pend.exists() == cut

    env.pop(holding.env)  # anyone else flashes, and finishes the job's
    p = subprocess.run(cmd, env=env, cwd=ROOT, capture_output=True, text=True, timeout=60, check=False)
    assert p.returncode == 0 and not pend.exists(), (p.stdout, p.stderr)
    assert [c for c in _calls(log) if c.startswith("flash")]


def test_a_flash_under_way_when_a_person_takes_over_is_written_to_the_end(keep, monkeypatch, tmp_path):  # noqa: F811 (the fixture)
    """#954: tools/fw-flash.sh writes in a session of its own, so that no caller's end cuts it."""
    finish = tmp_path / "finish"
    waits = f'i=0; while [ ! -e "{finish}" ] && [ $i -lt 300 ]; do sleep 0.1; i=$((i+1)); done'
    env, log, pending = _rig(tmp_path, f'echo "flash start" >> LOG\n{waits}\necho "flash done" >> LOG\n')
    for name, value in env.items():
        monkeypatch.setenv(name, value)
    monkeypatch.setattr(hwc_keeper, "RENEW_S", 0.2)
    monkeypatch.setattr(hwc_keeper, "END_S", 0.5)
    hub = Hub(lost=lambda: "flash start" in _calls(log))
    image = _firmware_image(tmp_path / "fw.bin")
    assert keep(hub, "--", "sh", str(ROOT / "tools/fw-flash.sh"), str(image)) == REFUSED
    assert "flash done" not in _calls(log)
    finish.touch()
    assert _until(lambda: "flash done" in _calls(log), 15), _calls(log)
    assert _until(lambda: any(c.startswith("launchctl bootstrap") for c in _calls(log)) and not pending.exists())


def _hub_plist(home: Path, state: Path | None) -> None:
    """A plist in Apple's XML layout with SP2_STATE_DIR not first in its dict (plutil reads by key, not position)."""
    keys = "" if state is None else f"\t\t<key>SP2_STATE_DIR</key>\n\t\t<string>{state}</string>\n"
    plist = home / "Library" / "LaunchAgents" / "com.stewart2.real.plist"
    plist.parent.mkdir(parents=True)
    plist.write_text(
        '<?xml version="1.0" encoding="UTF-8"?>\n'
        '<!DOCTYPE plist PUBLIC "-//Apple//DTD PLIST 1.0//EN" "http://www.apple.com/DTDs/PropertyList-1.0.dtd">\n'
        '<plist version="1.0">\n<dict>\n'
        "\t<key>Label</key>\n\t<string>com.stewart2.real</string>\n"
        "\t<key>EnvironmentVariables</key>\n\t<dict>\n"
        "\t\t<key>PATH</key>\n\t\t<string>/usr/bin:/bin</string>\n"
        f"{keys}"
        "\t</dict>\n</dict>\n</plist>\n"
    )


def test_an_image_older_than_its_build_inputs_is_refused_before_anything_moves(tmp_path):
    """(#1280) a failed rebuild leaves the last image and its sidecar, both consistent: only the mtime tells them stale."""
    env, log, _ = _rig(tmp_path, 'echo "flash $*" >> LOG\n')
    img = _firmware_image(tmp_path / "fw.bin")
    os.utime(img, (1, 1))
    os.utime(f"{img}.fw_id", (1, 1))
    p = subprocess.run(
        ["sh", str(ROOT / "tools/fw-flash.sh"), str(img)],
        env=env,
        cwd=ROOT,
        capture_output=True,
        text=True,
        timeout=60,
        check=False,
    )
    assert p.returncode == 2 and "older than" in p.stdout + p.stderr, (p.stdout, p.stderr)
    assert _calls(log) == [], _calls(log)


@pytest.mark.needs_host("macos", "tools/fw-flash.sh reads the hub's plist with plutil")
@allowed(premise="plutil is macOS's: this host is not darwin")
def test_the_pin_takes_the_state_dir_from_the_hub_plist_when_the_caller_exports_none(tmp_path):
    """(#1566) without SP2_STATE_DIR the pin wrote into <deploy>/design/out; the hub's plist names the state dir it reads."""
    env, log, _ = _rig(tmp_path, 'echo "flash $*" >> LOG\n')
    env.pop("SP2_STATE_DIR")
    hub_state, pin_saw = tmp_path / "hub-state", tmp_path / "pin-saw"
    _hub_plist(tmp_path, hub_state)
    _stub(
        tmp_path / "bin",
        "uv",
        f'echo "uv $*" >> {log}\n'
        f'case "$*" in\n*host.cal.fwpin*) echo "$SP2_STATE_DIR" > {pin_saw} ;;\n'
        '*--full*) echo \'{"motor": "on", "fault": null, "power": "off"}\' ;;\n'
        '*) echo \'{"state": {"power": "off"}}\' ;;\nesac\n',
    )
    img = _firmware_image(tmp_path / "fw.bin")
    p = subprocess.run(
        ["sh", str(ROOT / "tools/fw-flash.sh"), str(img)],
        env=env,
        cwd=ROOT,
        capture_output=True,
        text=True,
        timeout=60,
        check=False,
    )
    assert p.returncode == 0, (p.stdout, p.stderr)
    assert pin_saw.read_text().strip() == str(hub_state), (p.stdout, p.stderr)


@pytest.mark.parametrize("plist", ["missing", "without-state-dir"])
def test_no_state_dir_and_no_hub_plist_refuses_before_anything_moves(tmp_path, plist):
    env, log, _ = _rig(tmp_path, 'echo "flash $*" >> LOG\n')
    env.pop("SP2_STATE_DIR")
    if plist == "without-state-dir":
        _hub_plist(tmp_path, None)
    img = _firmware_image(tmp_path / "fw.bin")
    p = subprocess.run(
        ["sh", str(ROOT / "tools/fw-flash.sh"), str(img)],
        env=env,
        cwd=ROOT,
        capture_output=True,
        text=True,
        timeout=60,
        check=False,
    )
    assert p.returncode == 2 and "SP2_STATE_DIR" in p.stdout + p.stderr, (p.stdout, p.stderr)
    assert _calls(log) == [], _calls(log)
