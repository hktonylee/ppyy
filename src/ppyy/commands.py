"""Run commands immediately or build a deferred action with command()."""

from ._commands import command, run, run_powershell, run_shell

__all__ = ["command", "run", "run_powershell", "run_shell"]
