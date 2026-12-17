"""Register package installers in preference order."""

import shutil
from typing import Dict, Mapping, Optional, Sequence

from . import Task, command, item, platform
from ._items import Action


def package(
    binary: str,
    *,
    section: Optional[str] = None,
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
        methods["cargo"] = command("cargo", "install", "--", cargo)
    if uv:
        methods["uv"] = command("uv", "tool", "install", *uv.split())
    if "npm" in extra:
        methods["npm"] = extra.pop("npm")
    methods.update(extra)
    if apt and platform.is_ubuntu():
        methods["apt"] = command("sudo", "apt-get", "install", "-y", "--", apt)
    if brew and platform.is_macos():
        methods["brew"] = command("brew", "install", "--no-ask", "--", brew)
    if cask and platform.is_macos():
        methods["cask"] = command("brew", "install", "--no-ask", "--cask", "--", cask)
    return item(
        binary,
        section=section,
        done=installed,
        need=need,
        action_needs=managers,
        **methods,
    )
