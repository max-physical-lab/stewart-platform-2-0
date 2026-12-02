"""tools/cloud.py's bundle and job script. A bundle is the checkout's HEAD (git archive) plus its built products (web/assets, cad/out:
gitignored, most jobs need them), zstd-compressed; its S3 key names both, so the same code and products are uploaded once. The job
script runs inside the container: fetch and unpack the bundle, `uv sync --frozen`, run the command, upload the declared outputs and
the exit code under runs/<AWS_BATCH_JOB_ID>/ (the id is the same on every retry)."""

from __future__ import annotations

import hashlib
import os
import shlex
import subprocess
import tarfile
from pathlib import Path

DATA_DIRS = ("web/assets", "cad/out")
AWSCLI = "awscli==1.36.0"  # the container has no aws CLI; uvx runs this one (cached on the shared uv cache)


def assets_digest(repo: Path) -> str:
    """sha256 over (relative path, content sha256) of every file under DATA_DIRS: 16 hex chars; "none" when there are none."""
    h = hashlib.sha256()
    n = 0
    for d in DATA_DIRS:
        base = repo / d
        if not base.is_dir():
            continue
        for p in sorted(x for x in base.rglob("*") if x.is_file() and not x.is_symlink()):
            h.update(p.relative_to(repo).as_posix().encode() + b"\0")
            h.update(hashlib.file_digest(p.open("rb"), "sha256").digest())
            n += 1
    return h.hexdigest()[:16] if n else "none"


def bundle_key(sha: str, digest: str) -> str:
    return f"bundles/{sha}-{digest}.tar.zst"


def build_bundle(repo: Path, out: Path) -> None:
    """git archive HEAD, the data dirs appended, zstd -> out. The uncompressed tar is a temporary beside out."""
    tar = out.parent / (out.name + ".tmp.tar")
    subprocess.run(["git", "-C", str(repo), "archive", "--format=tar", "-o", str(tar), "HEAD"], check=True)
    with tarfile.open(tar, "a") as t:
        for d in DATA_DIRS:
            if (repo / d).is_dir():
                t.add(repo / d, arcname=d)
    try:
        subprocess.run(["zstd", "-q", "-T0", "-f", "-o", str(out), str(tar)], check=True)
    finally:
        tar.unlink(missing_ok=True)


def job_script(cmd: list[str], outputs: list[str]) -> str:
    """The container's command (`sh -c <this>`). The command runs with the synced venv first on PATH (`uv run pytest …` works, and so
    does a bare `pytest`). Env from the submit: CLOUD_BUCKET, CLOUD_BUNDLE; AWS_BATCH_JOB_ID is set by Batch."""
    q = shlex.quote
    lines = [
        "set -u",
        "mkdir -p /work && cd /work || exit 1",
        "if ! command -v zstd >/dev/null 2>&1; then apt-get update -qq >/dev/null && apt-get install -y -qq zstd >/dev/null || exit 1; fi",
        f"aws() {{ uvx --quiet --from {AWSCLI} aws \"$@\"; }}",
        'base="s3://$CLOUD_BUCKET/runs/$AWS_BATCH_JOB_ID"',
        'aws s3 cp "s3://$CLOUD_BUCKET/$CLOUD_BUNDLE" /work/bundle.tar.zst --only-show-errors || exit 1',
        "zstd -dc /work/bundle.tar.zst | tar -xf - || exit 1",
        "rm -f /work/bundle.tar.zst",
        "rc=0",
        "uv sync --frozen || rc=$?",
        'export PATH="/work/.venv/bin:$PATH"',
        f"if [ $rc -eq 0 ]; then {' '.join(q(c) for c in cmd)} || rc=$?; fi",
    ]
    lines.append("miss=0")
    for o in outputs:
        src, dst = q(o), '"$base/out/"' + q(o)
        lines.append(f"if [ -d {src} ]; then aws s3 cp --recursive --only-show-errors {src} {dst}; "
                     f"elif [ -f {src} ]; then aws s3 cp --only-show-errors {src} {dst}; "
                     f"else echo 'no output: {o}' >&2; miss=1; fi")
    # A declared output the command did not write is a failed job, whatever the command's own status: the exit code says so before it is uploaded
    # (fetch only checks that out/ is not empty, so a partial result would otherwise come back as success).
    lines.append('if [ "$miss" -ne 0 ] && [ "$rc" -eq 0 ]; then echo "declared output missing: exit 66" >&2; rc=66; fi')
    lines.append("printf '%s\\n' \"$rc\" | aws s3 cp - \"$base/exit_code\" --only-show-errors")
    lines.append('exit "$rc"')
    return "\n".join(lines) + "\n"


def normalize_output(o: str) -> str:
    p = os.path.normpath(o.rstrip("/"))
    if p.startswith("/") or p == "." or p == ".." or p.startswith("../"):
        raise ValueError(f"-o {o}: must be a path inside the checkout")
    return p
