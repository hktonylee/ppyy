"""Declare file tasks for the picker. Use files.ops for immediate operations."""

import os
import subprocess
import tempfile
from functools import partial
from pathlib import Path
from stat import S_IMODE
from typing import Callable, Dict, List, Mapping, Optional, Sequence, Tuple, Union

from .. import checks as _checks
from .._setup import Action, Task, prerequisite, setup
from ..commands import run, run_powershell
from ..patch import Patcher
from ..platform import is_wsl
from . import ops as ops

# Preserve existing imports while keeping each operation defined in one place.
from .ops import (
    append_once as append_once,
    inject as inject,
    link_to as link_to,
    parent_ready as parent_ready,
    replace_empty_dir as replace_empty_dir,
    replace_link as replace_link,
)

is_directory_existed = _checks.directory_exists
is_file_existed = _checks.file_exists

_Path = Union[str, Path]


def _windows_path(source: Path) -> str:
    path: str = run(
        "wslpath", "-w", source, text=True, capture_output=True
    ).stdout.strip()
    return path.replace("'", "''")


def _windows_link_done(source: Path, dst: str) -> bool:
    if not source.is_file():
        return False
    path = _windows_path(source)
    try:
        run_powershell(
            f'$link = Get-Item -LiteralPath "{dst}" -Force -ErrorAction Stop; '
            f"if ($link.LinkType -ne 'SymbolicLink' -or $link.Target -notcontains '{path}') "
            "{ exit 1 }",
            capture_output=True,
            timeout=5,
        )
    except subprocess.CalledProcessError:
        return False
    return True


_root = Path.cwd()
_home = Path.home()
_directories: Dict[Path, Optional[Task]] = {}


def configure(*, root: _Path, home: _Path) -> None:
    """Set paths before declaring file tasks and reset directory dependencies."""
    global _root, _home
    _root = Path(root).absolute()
    _home = Path(home)
    _directories.clear()


def _parent(target: Path) -> Sequence[Task]:
    parent = _directories.get(target.parent)
    return [parent] if parent else []


def directory(
    path: _Path, mode: int = 0o755, *, section: Optional[str] = None
) -> Optional[Task]:
    target = _home / path
    if (
        target != _home
        and target not in _directories
        and (not target.exists() or target.is_dir())
    ):

        @setup(
            str(path),
            section=section,
            action="mkdir",
            done_when=target.is_dir,
            need=_parent(target),
        )
        def mkdir() -> None:
            if target.parent in _directories and not ops.parent_ready(target):
                return
            target.mkdir(mode=mode, parents=True, exist_ok=True)

        _directories[target] = mkdir

    return _directories.get(target)


def bind_mount(
    src: _Path,
    dst: _Path,
    *,
    fstab: _Path = "/etc/fstab",
    section: Optional[str] = None,
) -> Optional[Task]:
    """Offer a persistent bind entry. Mount activation is separate."""
    source = _root / src
    target = _home / dst
    if target.is_symlink():
        return None
    table = Path(fstab)
    mount_dir = directory(dst, section=section)

    def field(path: Path) -> str:
        return str(path).translate(
            str.maketrans(
                {
                    "\\": r"\134",
                    " ": r"\040",
                    "\t": r"\011",
                    "\n": r"\012",
                }
            )
        )

    origin, mount = field(source), field(target)

    def entries(content: str) -> List[bool]:
        matches = []
        for line in content.splitlines():
            fields = line.split()
            if (
                len(fields) >= 2
                and not fields[0].startswith("#")
                and fields[1] == mount
            ):
                matches.append(
                    len(fields) >= 4
                    and fields[0] == origin
                    and "bind" in fields[3].split(",")
                )
        return matches

    def done() -> bool:
        return entries(table.read_text()) == [True]

    @setup(
        f"Bind {dst}", section=section, action="bind", done_when=done, need=[mount_dir]
    )
    def bind() -> None:
        if not source.is_dir() or target.is_symlink():
            raise ValueError(f"Invalid bind mount: {source} → {target}")
        if not target.is_dir():
            print(f"Skipping bind. Select mkdir for {target} first.")
            return
        content = table.read_text()
        matches = entries(content)
        if matches == [True]:
            return
        if matches or any(target.iterdir()):
            raise FileExistsError(target)
        separator = "\n" if content and not content.endswith("\n") else ""
        run(
            "sudo",
            "tee",
            "-a",
            table,
            input=f"{separator}{origin} {mount} none bind 0 0\n",
            text=True,
        )

    return bind


def windows_link(
    src: _Path,
    dst: str,
    *,
    key: Optional[str] = None,
    section: Optional[str] = None,
) -> None:
    """Offer a WSL-only preview. dst is a trusted PowerShell path expression."""
    source = _root / src

    @setup(
        "Windows symlink",
        key=key or f"Windows symlink {dst}",
        section=section,
        action="show",
        enabled=is_wsl,
        done_when=lambda: _windows_link_done(source, dst),
    )
    def preview() -> None:
        path = _windows_path(source)
        print(
            f"""PowerShell: New-Item -ItemType SymbolicLink -Path "{dst}" -Value '{path}'"""
        )


def _sources(
    src: Optional[_Path],
    dst: Optional[_Path],
    choices: Optional[Mapping[str, _Path]],
    default: str,
) -> Tuple[Path, Dict[str, Path]]:
    if dst is None or (src is None) == (choices is None):
        raise ValueError("Provide dst and exactly one of src or choices")
    if src is not None:
        return Path(dst), {default: _root / src}
    if not choices or any(not name.strip() or name == "skip" for name in choices):
        raise ValueError("Provide nonempty choices with valid action names")
    return Path(dst), {name: _root / path for name, path in choices.items()}


def link(
    src: Optional[_Path] = None,
    dst: Optional[_Path] = None,
    *,
    section: Optional[str] = None,
    choices: Optional[Mapping[str, _Path]] = None,
    need: Sequence[Optional[Task]] = (),
) -> Optional[Task]:
    """Offer a symbolic link to one source or a choice of named targets."""
    return _link(src, dst, section=section, hard=False, choices=choices, need=need)


def hardlink(src: _Path, dst: _Path, *, section: Optional[str] = None) -> None:
    """Offer a hard link to a single source."""
    _link(src, dst, section=section, hard=True)


def _link(
    src: Optional[_Path],
    dst: Optional[_Path],
    *,
    section: Optional[str],
    hard: bool,
    choices: Optional[Mapping[str, _Path]] = None,
    need: Sequence[Optional[Task]] = (),
) -> Optional[Task]:
    path, sources = _sources(src, dst, choices, "hardlink" if hard else "link")
    target = _home / path

    def done() -> bool:
        if target.is_symlink() == hard:
            return False
        for source in sources.values():
            try:
                if target.samefile(source):
                    return True
            except OSError:
                continue
        return False

    def setup_link_action(
        name: str, *, once: bool = False
    ) -> Callable[[Action], Action]:
        return setup(
            str(path),
            section=section,
            action=name,
            done_when=done,
            need=[*_parent(target), *need],
            once=once,
        )

    linked = done()
    if target.is_symlink() and not linked:
        return prerequisite(str(path), target.is_file) if target.is_file() else None

    if linked or not target.exists():
        if not linked:
            directory(path.parent, section=section)
        initial: Optional[Task] = None
        for name, source in sources.items():

            @setup_link_action(name)
            def create(source: Path = source) -> None:
                ops.link_to(source, target, hard)

            initial = initial or create
        return initial

    if target.is_file() and not hard:
        for name, source in sources.items():

            @setup_link_action(
                "backup_" + name if choices else "backup_and_link", once=True
            )
            def backup(source: Path = source) -> None:
                ops.replace_link(source, target)

        # A custom config already satisfies readers. Never force a backup.
        return prerequisite(str(path), target.is_file)

    if choices is None and not hard and target.is_dir() and not any(target.iterdir()):

        @setup_link_action("replace_empty_dir", once=True)
        def replace() -> None:
            ops.replace_empty_dir(sources["link"], target)

        return replace
    return None


def patch_if_exists(
    dst: _Path,
    patcher: Optional[Patcher] = None,
    *,
    marker: Optional[str] = None,
    src: Optional[_Path] = None,
    text: Optional[str] = None,
    before: Optional[bool] = None,
    key: Optional[str] = None,
    section: Optional[str] = None,
    need: Sequence[Optional[Task]] = (),
) -> Optional[Task]:
    """Offer a patch for a file that prerequisites may create."""
    target = _home / dst
    if patcher is None:
        if marker is None:
            raise ValueError("Provide a patcher or marker")
        if src is not None and text is None:
            snippet = (_root / src).read_text()
        elif text is not None and src is None:
            snippet = text
        else:
            raise ValueError("Provide exactly one of src or text")

        def done() -> bool:
            return target.exists() and snippet.rstrip() in target.read_text()

        def apply() -> None:
            ops.inject(target, marker, snippet, bool(before))

    else:
        if any(arg is not None for arg in (marker, src, text, before)):
            raise ValueError("Cannot combine patcher with marker, src, text or before")

        def read() -> str:
            with target.open(newline="") as stream:
                return stream.read()

        def done() -> bool:
            if not target.exists():
                return False
            content = read()
            try:
                return patcher(content) == content
            except ValueError:
                return False

        def apply() -> None:
            content = read()
            try:
                result = patcher(content)
            except ValueError as error:
                raise ValueError(f"{target}: {error}") from error
            if result == content:
                return
            try:
                stable = patcher(result) == result
            except ValueError as error:
                raise ValueError(f"Unstable patch for {target}: {error}") from error
            if not stable:
                raise ValueError(f"Unstable patch for {target}")
            with target.open("w", newline="") as stream:
                stream.write(result)

    @setup(
        target.name,
        key=key or str(dst),
        section=section,
        action="patch",
        once=True,
        done_when=done,
        need=need,
    )
    def patch() -> None:
        if target.exists():
            apply()

    return patch


def copy_file(
    src: Optional[_Path] = None,
    dst: Optional[_Path] = None,
    *,
    mode: Optional[int] = None,
    section: Optional[str] = None,
    choices: Optional[Mapping[str, _Path]] = None,
    need: Sequence[Optional[Task]] = (),
) -> Optional[Task]:
    """Offer copy actions and return a prerequisite for file existence."""
    path, sources = _sources(src, dst, choices, "copy")
    target = _home / path
    linked = target.is_symlink()
    if not target.is_file() and (target.exists() or linked):
        return None

    def no_follow(path: str, flags: int) -> int:
        return os.open(path, flags | os.O_NOFOLLOW)

    def write(source: Path, open_mode: str) -> None:
        if not ops.parent_ready(target):
            return
        data = source.read_bytes()
        with open(target, open_mode, opener=no_follow) as output:
            if mode is not None:
                os.fchmod(output.fileno(), mode)
            output.write(data)

    def matches() -> bool:
        if not target.is_file() or (choices is not None and target.is_symlink()):
            return False
        contents = target.read_bytes()
        return any(source.read_bytes() == contents for source in sources.values())

    def missing() -> bool:
        return not target.exists() and not target.is_symlink()

    def regular() -> bool:
        return target.is_file() and not target.is_symlink()

    def comparable() -> bool:
        return target.is_file() and target.is_symlink() == linked

    if missing():
        directory(path.parent, section=section)
    initial: Optional[Task] = None
    for name, source in sources.items():

        @setup(
            str(path),
            section=section,
            action=name,
            enabled=missing,
            done_when=matches,
            need=[*_parent(target), *need],
        )
        def copy(source: Path = source) -> None:
            write(source, "xb")

        initial = initial or copy

    # Consumers need a file, even when its contents differ from the source.
    if target.is_file():
        initial = prerequisite(str(path), target.is_file)

    def conflict(
        action: str, enabled: Callable[[], bool] = regular
    ) -> Callable[[Action], Action]:
        return setup(
            str(path),
            section=section,
            action=action,
            enabled=enabled,
            done_when=matches,
            once=True,
        )

    if choices is not None:
        for name, source in sources.items():

            @conflict("backup_" + name)
            def backup(source: Path = source) -> None:
                if source.read_bytes() != target.read_bytes():
                    ops._with_backup(target, partial(write, source, "xb"))

        return initial

    source = sources["copy"]

    @conflict("vimdiff", comparable)
    def vimdiff() -> None:
        run("vimdiff", source, target)

    @conflict("replace", comparable)
    def replace() -> None:
        if not linked:
            write(source, "wb")
            return
        # Replace the link itself while keeping the linked file intact.
        with tempfile.TemporaryDirectory(dir=target.parent) as directory:
            replacement = Path(directory) / target.name
            replacement.write_bytes(source.read_bytes())
            permissions = mode if mode is not None else S_IMODE(target.stat().st_mode)
            replacement.chmod(permissions)
            replacement.replace(target)

    @conflict("append")
    def append() -> None:
        write(source, "ab")

    return initial
