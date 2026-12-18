"""Immediate file operations on the supplied paths."""

import os
from functools import partial
from pathlib import Path

from .._setup import Action


def parent_ready(target: Path) -> bool:
    if target.parent.is_dir():
        return True
    print(f"Skipping {target}. Select mkdir for {target.parent} first.")
    return False


def link_to(source: Path, target: Path, hard: bool = False) -> None:
    if not source.exists():
        raise FileNotFoundError(source)
    if not parent_ready(target):
        return
    if target.exists() and target.is_symlink() != hard and target.samefile(source):
        return
    if hard:
        os.link(source, target)
    else:
        target.symlink_to(source)


def _with_backup(target: Path, create: Action) -> None:
    # Keep the original file available and never replace a directory.
    backup = target.with_name(target.name + ".bak")
    if (
        not target.is_file()
        or target.is_symlink()
        or backup.exists()
        or backup.is_symlink()
    ):
        raise FileExistsError(target)
    target.rename(backup)
    try:
        create()
    except Exception:
        backup.rename(target)
        raise


def replace_link(source: Path, target: Path) -> None:
    _with_backup(target, partial(link_to, source, target))


def replace_empty_dir(source: Path, target: Path) -> None:
    target.rmdir()
    try:
        link_to(source, target)
    except Exception:
        target.mkdir()
        raise


def append_once(path: Path, text: str) -> None:
    if not parent_ready(path):
        return
    current = path.read_text() if path.exists() else ""
    if text not in current:
        with path.open("a") as output:
            if current and not current.endswith("\n"):
                output.write("\n")
            output.write(text + "\n")


def inject(path: Path, marker: str, text: str, before: bool = False) -> None:
    content = path.read_text()
    if text.rstrip() in content:
        return
    lines = content.splitlines(keepends=True)
    index = next((i for i, line in enumerate(lines) if marker in line), None)
    if index is None:
        raise ValueError(f"Missing {marker} in {path}")
    if not lines[index].endswith("\n"):
        lines[index] += "\n"
    lines.insert(index if before else index + 1, text.rstrip() + "\n")
    path.write_text("".join(lines))
