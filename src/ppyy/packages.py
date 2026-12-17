"""Declare package managers and per-package installation choices."""

import shutil
import subprocess
from dataclasses import dataclass
from functools import partial
from typing import Callable, Dict, List, Optional, Sequence, Tuple, TypeVar

from . import _setup
from ._commands import run
from ._setup import Action, Predicate, Task, _Action, _Setup

_Installer = TypeVar("_Installer", bound=Callable[..., object])


@dataclass
class _Manager:
    install: Callable[..., object]
    need: Tuple[str, ...]
    conditions: List[Predicate]

    def available(self) -> bool:
        return all(check() for check in self.conditions)


_managers: Dict[str, _Manager] = {}


def brew_cask_installed(name: str) -> bool:
    """Check for an exact cask name in Homebrew's installed inventory."""
    if not shutil.which("brew"):
        return False
    result = run("brew", "list", "--cask", "-1", stdout=subprocess.PIPE, text=True)
    return name in result.stdout.splitlines()


def package_manager(
    name: str,
    *,
    need: Sequence[str] = (),
    enabled: Optional[Predicate] = None,
    disabled: Optional[Predicate] = None,
    enabled_any: Sequence[Predicate] = (),
    enabled_all: Sequence[Predicate] = (),
    disabled_any: Sequence[Predicate] = (),
    disabled_all: Sequence[Predicate] = (),
) -> Callable[[_Installer], _Installer]:
    """Register an installer whose prerequisites are setup labels."""
    matches = _setup._availability(
        enabled, disabled, enabled_any, enabled_all, disabled_any, disabled_all
    )

    def register(install: _Installer) -> _Installer:
        if name in _managers:
            raise ValueError(f"Duplicate package manager: {name}")
        conditions = [check for _, check in _setup._sections]
        _managers[name] = _Manager(install, tuple(need), conditions + [matches])
        return install

    return register


def _resolve(
    setups: Dict[Task, _Setup],
) -> Dict[Task, _Setup]:
    """Resolve managers after all sections and package choices are registered."""
    labels: Dict[str, List[Task]] = {}
    for task, spec in setups.items():
        if spec.label:
            labels.setdefault(spec.label, []).append(task)

    result = setups.copy()
    for spec in setups.values():
        for option in spec.need_first:
            if not isinstance(option, _Action) or not option.managed:
                continue
            manager = _managers.get(option.name)
            if manager is None:
                raise ValueError(f"Unknown package manager: {option.name}")
            required = []
            for label in manager.need:
                matches = labels.get(label, [])
                if len(matches) != 1:
                    raise ValueError(
                        f"Manager {option.name} requires a unique setup label "
                        f"{label!r}, found {len(matches)}"
                    )
                required.append(matches[0])
            result[option] = _Setup(
                need=tuple(required),
                conditions=manager.conditions,
                done_when=spec.done_when,
            )
    return result


def _install(name: str, args: Tuple[str, ...]) -> None:
    _managers[name].install(*args)


def package(
    binary: str,
    *,
    section: Optional[str] = None,
    need: Sequence[Optional[Task]] = (),
    done_when: Optional[Predicate] = None,
    **methods: object,
) -> Optional[Task]:
    """Offer managers in keyword order. Ellipsis uses the first binary alias."""
    aliases = binary.split(",")
    actions: Dict[str, Action] = {}
    managed = []
    for name, value in methods.items():
        if callable(value):
            actions[name] = value
            continue
        args: Tuple[str, ...]
        if value is ...:
            args = (aliases[0],)
        elif isinstance(value, str):
            args = (value,)
        elif isinstance(value, list) and all(isinstance(arg, str) for arg in value):
            args = tuple(value)
        else:
            raise TypeError(
                f"{name} expects ..., a string, a list of strings or a callable"
            )
        managed.append(name)
        actions[name] = partial(_install, name, args)

    def installed() -> bool:
        return any(shutil.which(name) for name in aliases)

    row = _setup._register_item(
        binary,
        actions,
        section=section,
        done=installed if done_when is None else done_when,
        need=need,
        managed=managed,
    )
    # Completed packages still need a method available on this platform.
    if row and len(managed) == len(actions):
        _setup._setups[row].conditions.append(
            lambda: any(_managers[name].available() for name in managed)
        )
    return row
