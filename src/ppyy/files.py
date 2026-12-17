"""Optional file operations and immediate file editing helpers."""

import os
import subprocess
import tempfile
from functools import partial
from pathlib import Path
from typing import Dict, List, Mapping, Optional, Sequence, Tuple, Union

from . import Predicate, Task, command, item, run, run_powershell, setup
from ._items import Action
from .platform import is_wsl

_Path = Union[str, Path]


def file_item(
    label: str,
    *,
    section: Optional[str] = None,
    done: Optional[Union[bool, Predicate]] = None,
    need: Sequence[Optional[Task]] = (),
    **actions: Action,
) -> Optional[Task]:
    return item(
        label,
        section=section,
        done=done,
        need=need,
        action_needs=None,
        **actions,
    )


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


def _switch_link(source: Path, target: Path, current: Path) -> None:
    if not source.exists():
        raise FileNotFoundError(source)
    if not target.is_symlink() or not target.samefile(current):
        raise FileExistsError(target)
    if target.samefile(source):
        return
    with tempfile.TemporaryDirectory(dir=str(target.parent)) as folder:
        link = Path(folder) / "link"
        link.symlink_to(source)
        link.replace(target)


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


class _Files:
    """Register file choices relative to a source directory and target home."""

    def configure(self, *, root: _Path, home: _Path) -> None:
        """Set paths before declaring file tasks and reset directory dependencies."""
        self.root = Path(root).absolute()
        self.home = Path(home)
        self.directories: Dict[Path, Optional[Task]] = {}

    def _parent(self, target: Path) -> Sequence[Task]:
        parent = self.directories.get(target.parent)
        return [parent] if parent else []

    def directory(
        self, path: _Path, mode: int = 0o755, *, section: Optional[str] = None
    ) -> Optional[Task]:
        target = self.home / path
        if (
            target != self.home
            and target not in self.directories
            and (not target.exists() or target.is_dir())
        ):
            self.directories[target] = file_item(
                str(path),
                section=section,
                done=target.is_dir(),
                need=self._parent(target),
                mkdir=partial(self._make_directory, target, mode),
            )

        return self.directories.get(target)

    def _make_directory(self, target: Path, mode: int) -> None:
        if target.parent in self.directories and not parent_ready(target):
            return
        target.mkdir(mode=mode, parents=True, exist_ok=True)

    def bind_mount(
        self,
        src: _Path,
        dst: _Path,
        *,
        fstab: _Path = "/etc/fstab",
        section: Optional[str] = None,
    ) -> Optional[Task]:
        """Offer a persistent bind entry. Mount activation is separate."""
        source = self.root / src
        target = self.home / dst
        if target.is_symlink():
            return None
        table = Path(fstab)
        mount_dir = self.directory(dst, section=section)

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

        return file_item(
            f"Bind {dst}", section=section, done=done, need=[mount_dir], bind=bind
        )

    def windows_link(
        self,
        src: _Path,
        dst: str,
        *,
        section: Optional[str] = None,
    ) -> None:
        """Offer a WSL-only preview. dst is a trusted PowerShell path expression."""
        source = self.root / src

        @setup(
            "Windows symlink",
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

    def hardlink(
        self, src: _Path, dst: _Path, *, section: Optional[str] = None
    ) -> None:
        self.link(src, dst, section=section, hard=True)

    def _sources(
        self,
        src: Optional[_Path],
        dst: Optional[_Path],
        choices: Optional[Mapping[str, _Path]],
        default: str,
    ) -> Tuple[Path, Dict[str, Path]]:
        if dst is None or (src is None) == (choices is None):
            raise ValueError("Provide dst and exactly one of src or choices")
        if src is not None:
            return Path(dst), {default: self.root / src}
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
        return Path(dst), {name: self.root / path for name, path in choices.items()}

    def link(
        self,
        src: Optional[_Path] = None,
        dst: Optional[_Path] = None,
        *,
        section: Optional[str] = None,
        hard: bool = False,
        choices: Optional[Mapping[str, _Path]] = None,
    ) -> None:
        """Offer a link to one source or a choice of named symlink targets."""
        if hard and choices is not None:
            raise ValueError("Named choices require symbolic links")
        path, sources = self._sources(src, dst, choices, "hardlink" if hard else "link")
        target = self.home / path
        actions: Dict[str, Action]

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

        if current is not None and choices is not None:
            actions = {
                name: partial(_switch_link, source, target, current)
                for name, source in sources.items()
            }
        elif current is not None or not target.exists():
            if current is None:
                self.directory(path.parent, section=section)
            actions = {
                name: partial(link_to, source, target, hard)
                for name, source in sources.items()
            }
        elif target.is_file() and not hard:
            actions = {
                ("backup_" + name if choices else "backup_and_link"): partial(
                    replace_link, source, target
                )
                for name, source in sources.items()
            }
        elif (
            choices is None
            and not hard
            and target.is_dir()
            and not any(target.iterdir())
        ):
            actions = {
                "replace_empty_dir": partial(replace_empty_dir, sources["link"], target)
            }
        else:
            return
        file_item(
            str(path),
            section=section,
            done=lambda: linked_source() is not None,
            need=self._parent(target),
            **actions,
        )

    def patch_if_exists(
        self,
        dst: _Path,
        *,
        marker: str,
        src: Optional[_Path] = None,
        text: Optional[str] = None,
        before: bool = False,
        section: Optional[str] = None,
        need: Sequence[Optional[Task]] = (),
    ) -> Optional[Task]:
        """Offer a patch for a file that prerequisites may create."""
        if src is not None and text is None:
            snippet = (self.root / src).read_text()
        elif text is not None and src is None:
            snippet = text
        else:
            raise ValueError("Provide exactly one of src or text")
        target = self.home / dst

        def done() -> bool:
            return target.exists() and snippet.rstrip() in target.read_text()

        def patch() -> None:
            if target.exists():
                inject(target, marker, snippet, before)

        return file_item(
            target.name, section=section, done=done, need=need, patch=patch
        )

    def copy_sample(
        self,
        src: Optional[_Path] = None,
        dst: Optional[_Path] = None,
        private: bool = False,
        *,
        section: Optional[str] = None,
        choices: Optional[Mapping[str, _Path]] = None,
        need: Sequence[Optional[Task]] = (),
    ) -> None:
        """Offer sample files. Extra prerequisites apply only to initial copies."""
        path, sources = self._sources(src, dst, choices, "copy")
        target = self.home / path
        if target.is_symlink() or target.is_dir():
            return

        def write(source: Path, mode: str) -> None:
            if not parent_ready(target):
                return
            data = source.read_bytes()
            with target.open(mode) as output:
                if private:
                    os.fchmod(output.fileno(), 0o600)
                output.write(data)

        if not target.exists():
            self.directory(path.parent, section=section)
            copies = {
                name: partial(write, source, "xb") for name, source in sources.items()
            }
            file_item(
                str(path),
                section=section,
                done=False,
                need=[*self._parent(target), *need],
                **copies,
            )
            return

        if choices is not None:
            contents = target.read_bytes()
            done = any(source.read_bytes() == contents for source in sources.values())

            def replace(source: Path) -> None:
                if source.read_bytes() != target.read_bytes():
                    _with_backup(target, partial(write, source, "xb"))

            replacements = {
                "backup_" + name: partial(replace, source)
                for name, source in sources.items()
            }
            file_item(str(path), section=section, done=done, need=(), **replacements)
            return

        source = sources["copy"]

        def diff() -> None:
            result = subprocess.run(["diff", "-u", source, target], check=False)
            if result.returncode != 1:
                result.check_returncode()

        file_item(
            str(path),
            section=section,
            done=source.read_bytes() == target.read_bytes(),
            diff=diff,
            replace=partial(write, source, "wb"),
            append=partial(write, source, "ab"),
            edit=command("vim", target),
            patch=command("vimdiff", source, target),
        )


_files = _Files()
configure = _files.configure
configure(root=Path("."), home=Path.home())

directory = _files.directory
bind_mount = _files.bind_mount
link = _files.link
windows_link = _files.windows_link
hardlink = _files.hardlink
copy_sample = _files.copy_sample
patch_if_exists = _files.patch_if_exists
