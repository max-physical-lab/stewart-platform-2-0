"""A recording's files may be retained independently. Read the mounted backup, write only to local state."""

from __future__ import annotations

import os
import time
from functools import cached_property
from pathlib import Path
from tempfile import TemporaryDirectory

from core import durable, paths, storage
from host.tapes import tapename


class RunLocations:
    """One catalogue scan or lookup. Never cache a mount or a trash decision across requests."""

    def __init__(self, state: Path | None = None):
        self.state = state or paths.state_dir()
        self.runs = self.state / "runs"
        self.tapes = self.state / "tapes"
        self.trash = self.state / "trash"

    @cached_property
    def archive(self) -> Path | None:
        table = paths.endpoints()
        root = Path(table["state_dir"]).expanduser()
        sim = table["services"].get("sim", {}).get("state_subdir")
        # The SIM service runs with its own state directory under the deployment's common backup.
        base = self.state.parent if self.state.name == sim else self.state
        if not os.environ.get("SP2_BACKUP_DEST") and base != root:
            return None  # a checkout or isolated session must never see the deployed hub's recordings
        return next(iter(storage.twins(self.state, state=base)), None)

    @cached_property
    def removed(self) -> dict[str, int]:
        """A local trash entry also hides older backup copies, even after a disk reconnect."""
        hidden: dict[str, int] = {}
        for folder in self.trash.glob("????????-??????-*"):
            if not folder.is_dir():
                continue
            stamp = folder.stat().st_mtime_ns
            for item in folder.iterdir():
                name = item.name.removesuffix(".offloaded")
                hidden[name] = max(stamp, hidden.get(name, 0))
        return hidden

    def find(self, *local: Path) -> Path:
        """Prefer any local variant. For a missing file return its local write destination."""
        for f in local:
            if f.is_file():
                return f
        if self.archive is not None:
            for f in local:
                copy = self.archive / f.relative_to(self.state)
                if self.visible(copy):
                    return copy
        return local[0]

    def visible(self, copy: Path) -> bool:
        if copy.is_symlink() or not copy.is_file():
            return False
        deleted = self.removed.get(copy.name)
        try:
            return deleted is None or copy.stat().st_mtime_ns > deleted
        except FileNotFoundError:
            return False

    def tape(self, name: str) -> Path:
        return self.find(self.tapes / (name + tapename.SUFFIX), self.tapes / (name + tapename.OLD_SUFFIX))

    def documents(self) -> list[Path]:
        docs = {f.name: f for f in self.runs.glob("*.json") if f.is_file()}
        if self.archive is not None:
            for f in (self.archive / "runs").glob("*.json"):
                if f.name not in docs and self.visible(f):
                    docs[f.name] = f
        docs.pop("index.json", None)
        return list(docs.values())

    def discard(self, name: str, parts: list[Path]) -> Path:
        """Move local parts and references to cold parts together, with move_all's same-volume rollback."""
        dest = durable.free_name(self.trash / f"{time.strftime('%Y%m%d-%H%M%S')}-{name}")
        self.trash.mkdir(parents=True, exist_ok=True)
        with TemporaryDirectory(dir=self.trash) as staging:
            files = []
            for part in parts:
                if part.is_relative_to(self.state):
                    files.append(part)
                else:
                    note = Path(staging) / (part.name + ".offloaded")
                    note.write_text(str(part))
                    files.append(note)
            durable.move_all(files, dest)
        return dest
