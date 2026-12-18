"""Pick Paths, Yield Your Way."""

from . import files, macos, packages, patch, platform
from ._commands import command, is_command_existed, run, run_powershell, run_shell
from ._interactive import execute_interactively
from ._resolver import execute
from ._setup import item, setup, setup_section
from .packages import package, package_manager

__all__ = [
    "command",
    "execute",
    "execute_interactively",
    "files",
    "is_command_existed",
    "item",
    "macos",
    "package",
    "package_manager",
    "packages",
    "patch",
    "platform",
    "run",
    "run_powershell",
    "run_shell",
    "setup",
    "setup_section",
]
