"""Optional file operations and immediate file editing helpers."""

import os
import subprocess
from functools import partial
from pathlib import Path
from typing import Callable, Dict, List, Mapping, Optional, Sequence, Tuple, Union

from . import _setup
from ._commands import run, run_powershell
from ._setup import Action, Predicate, Task, setup
from .platform import is_wsl

_Path = Union[str, Path]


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


def is_directory_existed(path: _Path) -> Predicate:
    """Return a live directory check for done_when."""
    return Path(path).is_dir


def is_file_existed(path: _Path) -> Predicate:
    """Return a live regular file check for done_when."""
    return Path(path).is_file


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
            if target.parent in _directories and not parent_ready(target):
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
    identifier: Optional[str] = None,
    section: Optional[str] = None,
) -> None:
    """Offer a WSL-only preview. dst is a trusted PowerShell path expression."""
    source = _root / src

    @setup(
        "Windows symlink",
        identifier=identifier or f"Windows symlink {dst}",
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
    if not choices or any(
        not name.strip()
        or name
        in {
            "skip",
            "need",
            "action_needs",
            "done",
            "section",
            "label",
        }
        for name in choices
    ):
        raise ValueError("Provide nonempty choices with valid action names")
    return Path(dst), {name: _root / path for name, path in choices.items()}


def link(
    src: Optional[_Path] = None,
    dst: Optional[_Path] = None,
    *,
    section: Optional[str] = None,
    choices: Optional[Mapping[str, _Path]] = None,
) -> None:
    """Offer a symbolic link to one source or a choice of named targets."""
    _link(src, dst, section=section, hard=False, choices=choices)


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
) -> None:
    path, sources = _sources(src, dst, choices, "hardlink" if hard else "link")
    target = _home / path

    def linked_source() -> Optional[Path]:
        if target.is_symlink() == hard:
            return None
        for source in sources.values():
            try:
                if target.samefile(source):
                    return source
            except OSError:
                continue
        return None

    current = linked_source()
    if target.is_symlink() and current is None:
        return

    def done() -> bool:
        return linked_source() is not None

    if current is not None or not target.exists():
        if current is None:
            directory(path.parent, section=section)
        for name, source in sources.items():

            @setup(
                str(path),
                section=section,
                action=name,
                done_when=done,
                need=_parent(target),
            )
            def create(source: Path = source) -> None:
                link_to(source, target, hard)

    elif target.is_file() and not hard:
        for name, source in sources.items():

            @setup(
                str(path),
                section=section,
                action="backup_" + name if choices else "backup_and_link",
                done_when=done,
                need=_parent(target),
                once=True,
            )
            def backup(source: Path = source) -> None:
                replace_link(source, target)

    elif choices is None and not hard and target.is_dir() and not any(target.iterdir()):

        @setup(
            str(path),
            section=section,
            action="replace_empty_dir",
            done_when=done,
            need=_parent(target),
            once=True,
        )
        def replace() -> None:
            replace_empty_dir(sources["link"], target)


def patch_if_exists(
    dst: _Path,
    *,
    marker: str,
    src: Optional[_Path] = None,
    text: Optional[str] = None,
    before: bool = False,
    identifier: Optional[str] = None,
    section: Optional[str] = None,
    need: Sequence[Optional[Task]] = (),
) -> Optional[Task]:
    """Offer a patch for a file that prerequisites may create."""
    if src is not None and text is None:
        snippet = (_root / src).read_text()
    elif text is not None and src is None:
        snippet = text
    else:
        raise ValueError("Provide exactly one of src or text")
    target = _home / dst

    def done() -> bool:
        return target.exists() and snippet.rstrip() in target.read_text()

    @setup(
        target.name,
        identifier=identifier or str(dst),
        section=section,
        action="patch",
        once=True,
        done_when=done,
        need=need,
    )
    def patch() -> None:
        if target.exists():
            inject(target, marker, snippet, before)

    return patch


def copy_sample(
    src: Optional[_Path] = None,
    dst: Optional[_Path] = None,
    *,
    mode: Optional[int] = None,
    section: Optional[str] = None,
    choices: Optional[Mapping[str, _Path]] = None,
    need: Sequence[Optional[Task]] = (),
) -> Optional[Task]:
    """Offer sample actions and return the prerequisite that the file exists."""
    path, sources = _sources(src, dst, choices, "copy")
    target = _home / path
    if not target.is_file() and (target.exists() or target.is_symlink()):
        return None

    def write(source: Path, open_mode: str) -> None:
        if not parent_ready(target):
            return
        data = source.read_bytes()
        with target.open(open_mode) as output:
            if mode is not None:
                os.fchmod(output.fileno(), mode)
            output.write(data)

    def matches() -> bool:
        if not target.is_file() or target.is_symlink():
            return False
        contents = target.read_bytes()
        return any(source.read_bytes() == contents for source in sources.values())

    def missing() -> bool:
        return not target.exists() and not target.is_symlink()

    def regular() -> bool:
        return target.is_file() and not target.is_symlink()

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

    # Consumers need a file, even when its contents differ from the sample.
    if target.is_file():
        initial = _setup._Row(str(path), str(path))
        _setup._setups[initial] = _setup._Setup(
            conditions=[target.is_file], done_when=[target.is_file]
        )

    def conflict(action: str) -> Callable[[Action], Action]:
        return setup(
            str(path),
            section=section,
            action=action,
            enabled=regular,
            done_when=matches,
            once=True,
        )

    if choices is not None:
        for name, source in sources.items():

            @conflict("backup_" + name)
            def backup(source: Path = source) -> None:
                if source.read_bytes() != target.read_bytes():
                    _with_backup(target, partial(write, source, "xb"))

        return initial

    source = sources["copy"]

    @conflict("vimdiff")
    def vimdiff() -> None:
        run("vimdiff", source, target)

    @conflict("replace")
    def replace() -> None:
        write(source, "wb")

    @conflict("append")
    def append() -> None:
        write(source, "ab")

    return initial
