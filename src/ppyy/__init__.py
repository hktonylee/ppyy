"""Pick Paths, Yield Your Way."""

from . import checks, commands, files, macos, packages, patch, platform
from ._interactive import execute_interactively
from ._resolver import execute
from ._setup import item, setup, setup_section
from .checks import command_exists as is_command_existed
from .commands import command, run, run_powershell, run_shell
from .packages import package, package_manager

__all__ = [
    "checks",
    "command",
    "commands",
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
