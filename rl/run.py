"""A run directory, the same on every machine: config, manifest, TensorBoard, checkpoints, the logs.

    <run>/config.json      the resolved config (rl/profiles.py resolve); a resume keeps it
    <run>/manifest.json    git SHA (and whether the tree was dirty), the law's and the bank's stamps, the host, the
                           times it started and was resumed
    <run>/tb/              TensorBoard
    <run>/ckpt/latest/     model.zip (SB3: the policy and its optimizer), state.pkl (the teacher, every RNG, the
                           step count, wall time): written to ckpt/.tmp and renamed (a crash mid-write keeps the last)
    <run>/progress.jsonl   per iteration; <run>/frontier.jsonl per frontier evaluation; <run>/actor.json the best
A checkpoint is taken between iterations, so a resume repeats nothing it learned; the environments start new
episodes (their mid-episode state is not saved). With the cloud profile the directory is synced to S3 after every
checkpoint (`aws s3 sync`), and `--resume` on a machine without it pulls it first.
"""

from __future__ import annotations

import json
import pickle
import platform
import shutil
import subprocess
import time
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent


def _git(*args: str) -> str:
    try:
        return subprocess.run(["git", *args], cwd=ROOT, capture_output=True, text=True, check=True).stdout.strip()
    except (OSError, subprocess.CalledProcessError):
        return "unknown"


class Run:
    def __init__(self, path: Path, config: dict | None = None, stamps: dict | None = None, s3: str | None = None):
        self.path, self.s3 = Path(path), s3
        if s3 and not (self.path / "config.json").exists():
            subprocess.run(["aws", "s3", "sync", f"{s3}/{self.path.name}", str(self.path), "--only-show-errors"], check=False)
        self.path.mkdir(parents=True, exist_ok=True)
        cfg = self.path / "config.json"
        self.resumed = cfg.exists()
        if self.resumed:
            self.config = json.loads(cfg.read_text())
        else:
            self.config = dict(config or {})
            cfg.write_text(json.dumps(self.config, indent=1))
        man = self.path / "manifest.json"
        m = json.loads(man.read_text()) if man.exists() else {"created": time.time(), "resumes": []}
        if self.resumed:
            off = {k: (m.get(k), v) for k, v in (stamps or {}).items() if m.get(k) != v}
            if off:  # the law or the bank changed under the run (a relabel, a refit): not this run's to continue
                raise RuntimeError(f"{self.path}: resumed under other stamps {off} (saved, now): a fresh run")
            m["resumes"].append({"t": time.time(), "host": platform.node(), "git": _git("rev-parse", "HEAD")})
        else:
            m.update({"git": _git("rev-parse", "HEAD"), "dirty": bool(_git("status", "--porcelain")), "host": platform.node(), **(stamps or {})})
        man.write_text(json.dumps(m, indent=1))
        self.manifest = m
        self._tb = None

    @property
    def tb(self):
        if self._tb is None:
            from torch.utils.tensorboard import SummaryWriter
            self._tb = SummaryWriter(str(self.path / "tb"))
        return self._tb

    def log(self, name: str, row: dict, step: int) -> None:
        with open(self.path / f"{name}.jsonl", "a") as f:
            f.write(json.dumps(row) + "\n")
        for k, v in row.items():
            if isinstance(v, (int, float)) and v is not None:
                self.tb.add_scalar(f"{name}/{k}", v, step)

    def save(self, model, state: dict) -> None:
        tmp, dst = self.path / "ckpt" / ".tmp", self.path / "ckpt" / "latest"
        shutil.rmtree(tmp, ignore_errors=True)
        tmp.mkdir(parents=True)
        model.save(tmp / "model.zip")
        (tmp / "state.pkl").write_bytes(pickle.dumps(state))
        old = self.path / "ckpt" / "previous"
        shutil.rmtree(old, ignore_errors=True)
        if dst.exists():
            dst.rename(old)
        tmp.rename(dst)
        if self.s3:
            subprocess.Popen(["aws", "s3", "sync", str(self.path), f"{self.s3}/{self.path.name}", "--only-show-errors"])

    def checkpoint(self) -> tuple[Path, dict] | None:
        d = self.path / "ckpt" / "latest"
        if not (d / "state.pkl").exists():
            return None
        return d / "model.zip", pickle.loads((d / "state.pkl").read_bytes())
