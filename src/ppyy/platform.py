"""Unix platform checks usable directly or as ppyy predicates."""

import platform
import sys
from pathlib import Path
from typing import Dict, Optional, Tuple

from . import Context


def is_macos(ctx: Optional[Context] = None) -> bool:
    return sys.platform == "darwin"


def is_linux(ctx: Optional[Context] = None) -> bool:
    return sys.platform == "linux"


def is_wsl(ctx: Optional[Context] = None) -> bool:
    return "microsoft" in platform.release().lower()


def _os_release() -> Dict[str, str]:
    """Read the Linux distribution ID and version, including on Python 3.6."""
    if not is_linux():
        return {}
    for path in (Path("/etc/os-release"), Path("/usr/lib/os-release")):
        try:
            lines = path.read_text().splitlines()
        except OSError:
            continue
        release = {}
        for line in lines:
            key, _, value = line.partition("=")
            if key in ("ID", "VERSION_ID"):
                release[key] = value.strip().strip("\"'")
        return release
    return {}


def _ubuntu_version(value: str) -> Tuple[int, int]:
    year, month = value.split(".")
    return int(year), int(month)


def is_ubuntu(ctx: Optional[Context] = None, *, before: Optional[str] = None) -> bool:
    """Match Ubuntu, optionally requiring a known release earlier than YY.MM."""
    release = _os_release()
    if release.get("ID") != "ubuntu":
        return False
    if before is None:
        return True
    try:
        current = _ubuntu_version(release.get("VERSION_ID", ""))
    except ValueError:
        return False
    return current < _ubuntu_version(before)
