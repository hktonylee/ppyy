"""Optional file operations and immediate file editing helpers."""

import os
import subprocess
from functools import partial
from pathlib import Path
from typing import Optional, Set, Union

from . import command, item
from ._items import Action

_Path = Union[str, Path]


def file_item(
    section: str, label: str, *, done: Optional[bool] = None, **actions: Action
) -> None:
    item(section, label, key_prefix="file:", done=done, **actions)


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


def replace_link(source: Path, target: Path) -> None:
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
        link_to(source, target)
    except Exception:
        backup.rename(target)
        raise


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


class Files:
    """Register file choices relative to a source directory and target home."""

    def __init__(self, root: Path, home: Path) -> None:
        self.root = root.absolute()
        self.home = home
        self.directories: Set[Path] = set()

    def directory(self, section: str, path: _Path, mode: int = 0o755) -> None:
        target = self.home / path
        if (
            target != self.home
            and target not in self.directories
            and (not target.exists() or target.is_dir())
        ):
            self.directories.add(target)
            file_item(
                section,
                str(path),
                done=target.is_dir(),
                mkdir=partial(self._make_directory, target, mode),
            )

    def _make_directory(self, target: Path, mode: int) -> None:
        if target.parent in self.directories and not parent_ready(target):
            return
        target.mkdir(mode=mode, parents=True, exist_ok=True)

    def hardlink(self, section: str, src: _Path, dst: _Path) -> None:
        self.link(section, src, dst, hard=True)

    def link(self, section: str, src: _Path, dst: _Path, *, hard: bool = False) -> None:
        source, target = self.root / src, self.home / dst
        exists = target.exists()
        linked = (
            exists
            and target.is_symlink() != hard
            and source.exists()
            and target.samefile(source)
        )
        if target.is_symlink() and not linked:
            return
        if linked or not exists:
            if not exists:
                self.directory(section, Path(dst).parent)
            action = "hardlink" if hard else "link"
            file_item(
                section,
                str(dst),
                done=linked,
                **{action: partial(link_to, source, target, hard)},
            )
        elif target.is_dir() and not hard and not any(target.iterdir()):
            file_item(
                section,
                str(dst),
                done=False,
                replace_empty_dir=partial(replace_empty_dir, source, target),
            )
        elif target.is_file() and not hard:
            file_item(
                section,
                str(dst),
                done=False,
                backup_and_link=partial(replace_link, source, target),
            )

    def copy_sample(
        self, section: str, src: _Path, dst: _Path, private: bool = False
    ) -> None:
        source, target = self.root / src, self.home / dst
        if target.is_symlink() or target.is_dir():
            return

        def write(mode: str) -> None:
            if not parent_ready(target):
                return
            data = source.read_bytes()
            with target.open(mode) as output:
                if private:
                    os.fchmod(output.fileno(), 0o600)
                output.write(data)

        def diff() -> None:
            result = subprocess.run(["diff", "-u", source, target], check=False)
            if result.returncode != 1:
                result.check_returncode()

        if not target.exists():
            self.directory(section, Path(dst).parent)
            file_item(section, str(dst), done=False, copy=partial(write, "xb"))
        else:
            file_item(
                section,
                str(dst),
                done=source.read_bytes() == target.read_bytes(),
                diff=diff,
                replace=partial(write, "wb"),
                append=partial(write, "ab"),
                edit=command("vim", target),
                patch=command("vimdiff", source, target),
            )


_files = Files(Path("."), Path.home())
directory = _files.directory
link = _files.link
hardlink = _files.hardlink
copy_sample = _files.copy_sample
