"""tools/felix-run.sh ship_: a machine with no main copy of the products (a node) keeps what it was shipped, by content hash: the next run of the
same bytes ships nothing, a rebuilt set ships only what differs, and two runs saving the same bytes at once do not nest one in the other. TAKE
and SAVE are the remote halves, run here against a fake HOME (no ssh)."""

import hashlib
import subprocess
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent
SCRIPT = (ROOT / "tools" / "felix-run.sh").read_text()


def remote_script(name: str) -> str:
    i = SCRIPT.index(f"{name}='") + len(name) + 2
    j = i
    while True:
        j = SCRIPT.index("'", j)
        if SCRIPT[j : j + 4] == "'\\''":
            j += 4
            continue
        return SCRIPT[i:j].replace("'\\''", "'")


class Node:
    def __init__(self, tmp: Path) -> None:
        self.tmp = tmp
        self.src = tmp / "src"
        (self.src / "web" / "assets").mkdir(parents=True)
        (self.src / "cad" / "out").mkdir(parents=True)
        self.put("web/assets/rig.json", "rig")
        self.put("web/assets/only here.json", "space")
        self.put("cad/out/p.step", "step")
        self.home = tmp / "home"
        self.home.mkdir()
        self.n = 0

    def put(self, rel: str, text: str) -> None:
        (self.src / rel).write_text(text)

    def sums(self) -> str:
        files = sorted(p.relative_to(self.src).as_posix() for p in self.src.rglob("*") if p.is_file())
        return "".join(f"{hashlib.sha256((self.src / f).read_bytes()).hexdigest()}  {f}\n" for f in files)

    def key(self) -> str:
        return hashlib.sha256(self.sums().encode()).hexdigest()[:16]

    def sh(self, name: str, run: Path, stdin: str = "") -> subprocess.CompletedProcess[str]:
        args = [
            "sh",
            "-c",
            remote_script(name),
            "sh",
            str(run),
            str(self.home / "proj"),
            self.key(),
            "web/assets",
            "cad/out",
        ]
        return subprocess.run(
            args,
            input=stdin,
            capture_output=True,
            text=True,
            env={"HOME": str(self.home), "PATH": "/usr/bin:/bin"},
            check=True,
        )

    def ship(self) -> tuple[Path, list[str]]:
        """One run: TAKE (what must travel), the tar of exactly that, SAVE. Returns the run directory and the paths sent."""
        self.n += 1
        run = self.tmp / f"run{self.n}"
        run.mkdir()
        sent = [p for p in self.sh("TAKE", run, self.sums()).stdout.splitlines() if p]
        if sent:
            tar = subprocess.run(
                ["tar", "-C", str(self.src), "-cf", "-", *sent], capture_output=True, check=True
            ).stdout
            subprocess.run(["tar", "-C", str(run), "-xf", "-"], input=tar, check=True)
        self.sh("SAVE", run)
        return run, sent

    def files(self, run: Path) -> list[str]:
        return sorted(p.relative_to(run).as_posix() for p in run.rglob("*") if p.is_file())


def test_the_same_bytes_ship_once_and_a_rebuild_ships_only_what_differs(tmp_path):
    n = Node(tmp_path)
    run, sent = n.ship()
    assert len(sent) == 3 and "web/assets/only here.json" in sent
    run, sent = n.ship()
    assert sent == [] and n.files(run) == ["cad/out/p.step", "web/assets/only here.json", "web/assets/rig.json"]
    n.put("web/assets/rig.json", "rig2")
    run, sent = n.ship()
    assert (
        sent == ["web/assets/rig.json"]
        and (run / "web/assets/rig.json").read_text() == "rig2"
        and (run / "cad/out/p.step").exists()
    )
    assert len(list((n.home / ".cache" / "sp2-assets").iterdir())) == 2


def test_a_file_the_new_set_no_longer_has_is_not_in_the_run(tmp_path):
    n = Node(tmp_path)
    n.ship()
    (n.src / "cad/out/p.step").unlink()
    run, _ = n.ship()
    assert n.files(run) == ["web/assets/only here.json", "web/assets/rig.json"]


def test_only_the_newest_three_sets_are_kept(tmp_path):
    n = Node(tmp_path)
    for i in range(5):
        n.put("web/assets/rig.json", f"v{i}")
        n.ship()
    kept = [p for p in (n.home / ".cache" / "sp2-assets").iterdir()]
    assert len(kept) == 3 and not any(p.name.startswith(".") for p in kept)


def test_two_runs_saving_the_same_bytes_do_not_nest_one_set_in_the_other(tmp_path):
    n = Node(tmp_path)
    run_a, run_b = tmp_path / "a", tmp_path / "b"
    for r in (run_a, run_b):
        r.mkdir()
        subprocess.run(["cp", "-R", str(n.src / "web"), str(n.src / "cad"), str(r)], check=True)
    n.sh("SAVE", run_a)
    (
        n.home / ".cache" / "sp2-assets" / f".lock-{n.key()}"
    ).mkdir()  # the second run arrives while the first still saves
    n.sh("SAVE", run_b)
    cache = n.home / ".cache" / "sp2-assets"
    assert [p.name for p in cache.iterdir() if not p.name.startswith(".")] == [n.key()]
    assert not any(p.name.startswith(".new") for p in (cache / n.key()).iterdir())
