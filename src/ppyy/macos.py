"""Declare macOS preferences as picker actions."""

import plistlib
import subprocess
from typing import Dict, Mapping, Optional, Tuple, Union, cast

from . import platform
from ._commands import run
from ._setup import Action, setup

_Value = Union[bool, int, str, Dict[str, str]]


def _read(domain: str, flags: Tuple[str, ...]) -> Dict[str, object]:
    result = subprocess.run(
        ["defaults", *flags, "export", domain, "-"],
        stdout=subprocess.PIPE,
        stderr=subprocess.DEVNULL,
        check=False,
    )
    if result.returncode:
        return {}
    return cast(Dict[str, object], plistlib.loads(result.stdout))


def _arguments(value: _Value) -> Tuple[str, ...]:
    if isinstance(value, bool):
        return "-bool", str(value).lower()
    if isinstance(value, int):
        return "-int", str(value)
    if isinstance(value, str):
        return "-string", value
    if isinstance(value, dict):
        return ("-dict-add", *(part for pair in value.items() for part in pair))
    raise TypeError("Expected a boolean, integer, string or string dictionary")


def defaults(
    label: str,
    *,
    domain: str,
    settings: Mapping[str, _Value],
    current_host: bool = False,
    section: Optional[str] = None,
) -> Action:
    """Offer one macOS defaults domain, merging string dictionaries by key."""
    flags = ("-currentHost",) if current_host else ()

    def done() -> bool:
        actual = _read(domain, flags)
        for key, expected in settings.items():
            value = actual.get(key)
            if isinstance(expected, dict):
                if not isinstance(value, dict) or not expected.items() <= value.items():
                    return False
            elif type(value) is not type(expected) or value != expected:
                return False
        return True

    @setup(
        label, section=section, action="apply", enabled=platform.is_macos, done_when=done
    )
    def apply() -> None:
        for key, value in settings.items():
            run("defaults", *flags, "write", domain, key, *_arguments(value))

    return apply
