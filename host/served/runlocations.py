"""A recording's files may be retained independently. Read the mounted backup, write only to local state."""

from __future__ import annotations

from functools import cached_property
from pathlib import Path
from tempfile import TemporaryDirectory

from core import paths, storage
from hwc import runs


class RunLocations(runs.Folder):
    """One catalogue scan or lookup. Never cache a mount or a trash decision across requests."""

    def __init__(self, state: Path | None = None):
        super().__init__(state or paths.state_dir())

    @cached_property
    def archive(self) -> Path | None:
        return next(iter(storage.twins(self.state, state=self.state)), None)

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

    def documents(self) -> list[Path]:
        docs = {f.name: f for f in self.runs.glob("*.json") if f.is_file()}
        if self.archive is not None:
            for f in (self.archive / "runs").glob("*.json"):
                if f.name not in docs and self.visible(f):
                    docs[f.name] = f
        docs.pop("index.json", None)
        return list(docs.values())

    def discard(self, name: str, parts: list[Path]) -> Path:
        """Move local parts and references to cold parts together (hwc.runs' trash entry): a part outside this state stays where it is."""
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
            return super().discard(name, files)
