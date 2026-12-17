"""Register package installers in preference order."""

import shutil
import subprocess
from functools import partial
from typing import Dict, Mapping, Optional, Sequence

from . import Task, item, platform, run
from ._items import Action


def _install(*args: str) -> Action:
    # Keep installers from reading stdin or opening the picker's terminal.
    return partial(run, *args, stdin=subprocess.DEVNULL, start_new_session=True)


def package(
    section: str,
    binary: str,
    *,
    apt: Optional[str] = None,
    brew: Optional[str] = None,
    cargo: Optional[str] = None,
    uv: Optional[str] = None,
    cask: Optional[str] = None,
    need: Sequence[Optional[Task]] = (),
    managers: Optional[Mapping[str, Task]] = None,
    **extra: Action,
) -> Optional[Task]:
    """Check comma-separated binary aliases and offer applicable installers."""
    installed = any(shutil.which(name) for name in binary.split(","))
    methods: Dict[str, Action] = {}
    if cargo:
        methods["cargo"] = _install("cargo", "install", "--", cargo)
    if uv:
        methods["uv"] = _install("uv", "tool", "install", *uv.split())
    if "npm" in extra:
        methods["npm"] = extra.pop("npm")
    methods.update(extra)
    if apt and platform.is_ubuntu():
        methods["apt"] = partial(
            run,
            "sudo",
            "-n",
            "DEBIAN_FRONTEND=noninteractive",
            "apt-get",
            "install",
            "-y",
            "--",
            apt,
            stdin=subprocess.DEVNULL,
        )
    if brew and platform.is_macos():
        methods["brew"] = _install("brew", "install", "--no-ask", "--", brew)
    if cask and platform.is_macos():
        methods["cask"] = _install("brew", "install", "--no-ask", "--cask", "--", cask)
    return item(
        section,
        binary,
        done=installed,
        need=need,
        action_needs=managers,
        **methods,
    )
