"""Immediate and deferred subprocess commands."""

import os
import shutil
import subprocess
import sys
from functools import partial
from typing import Any, Callable, List, Optional, Union

_Arg = Union[str, bytes, "os.PathLike[str]", "os.PathLike[bytes]"]


def is_command_existed(name: str) -> Callable[[], bool]:
    """Return a predicate that checks the current PATH for an executable."""
    return lambda: shutil.which(name) is not None


def run(*args: _Arg, **kwargs: Any) -> "subprocess.CompletedProcess[Any]":
    """Run a command immediately and raise on nonzero exit."""
    if sys.version_info < (3, 7):
        if "text" in kwargs:
            kwargs["universal_newlines"] = kwargs.pop("text")
        if kwargs.pop("capture_output", False):
            if kwargs.get("stdout") is not None or kwargs.get("stderr") is not None:
                raise ValueError("stdout and stderr cannot be used with capture_output")
            kwargs["stdout"] = kwargs["stderr"] = subprocess.PIPE
    return subprocess.run(args, check=True, **kwargs)


def _shell_path() -> Optional[List[str]]:
    # Include interactive startup files. Delimit PATH separately from shell output.
    try:
        result = run(
            os.environ.get("SHELL") or "/bin/sh",
            "-lic",
            r"""printf '\000%s\000' "$PATH" """,
            stdin=subprocess.DEVNULL,
            capture_output=True,
            timeout=10,
        )
    except (OSError, subprocess.SubprocessError):
        return None
    parts = os.fsdecode(result.stdout).split("\0")
    if len(parts) < 3:
        return None
    return [
        path
        for path in parts[-2].split(os.pathsep)
        if os.path.isabs(path) and os.path.isdir(path)
    ]


def _merge_path(before: List[str], after: List[str]) -> None:
    # Keep process-specific entries and insert new directories in shell order.
    paths = os.get_exec_path()
    index = 0
    for path in dict.fromkeys(after):
        if path in paths:
            index = paths.index(path) + 1
        elif path not in before:
            paths.insert(index, path)
            index += 1
    if paths != os.get_exec_path():
        os.environ["PATH"] = os.pathsep.join(paths)


def run_shell(
    script: Union[str, bytes],
    *args: _Arg,
    shell: str = "sh",
    export_path: bool = False,
    **kwargs: Any,
) -> "subprocess.CompletedProcess[Any]":
    """Run a script and optionally import new login-shell PATH directories."""
    before = _shell_path() if export_path else None
    # For sh -c, reserve $0 so the first installer argument becomes $1.
    result = run(shell, "-c", script, "--", *args, **kwargs)
    if before is not None:
        after = _shell_path()
        if after is not None:
            _merge_path(before, after)
    return result


def run_powershell(script: str, **kwargs: Any) -> "subprocess.CompletedProcess[Any]":
    """Run a Windows PowerShell script without profiles or prompts."""
    return run(
        "powershell.exe", "-NoProfile", "-NonInteractive", "-Command", script, **kwargs
    )


def command(*args: _Arg) -> Callable[[], "subprocess.CompletedProcess[Any]"]:
    """Return a zero-argument callable that runs the command when invoked."""
    return partial(run, *args)
