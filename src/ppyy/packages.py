"""Declare package managers and per-package installation choices."""

import shutil
from dataclasses import dataclass, replace
from functools import partial
from typing import Callable, Dict, List, Optional, Sequence, Tuple, TypeVar

from . import _setup
from ._setup import Action, Predicate, Task, _Action, _Setup, setup

_Installer = TypeVar("_Installer", bound=Callable[..., object])


@dataclass
class _Manager:
    install: Callable[..., object]
    need: Tuple[str, ...]
    conditions: List[Predicate]

    def available(self) -> bool:
        return all(check() for check in self.conditions)


_managers: Dict[str, _Manager] = {}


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
    for option, method in setups.items():
        if not isinstance(option, _Action) or not isinstance(option.run, _Install):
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
        result[option] = replace(method, need=method.need + tuple(required))
    return result


@dataclass(eq=False)
class _Install:
    name: str
    args: Tuple[str, ...]

    def available(self) -> bool:
        return _managers[self.name].available()

    def __call__(self) -> None:
        _managers[self.name].install(*self.args)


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
    for name, value in methods.items():
        if callable(value):
            actions[name] = partial(value)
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
        actions[name] = _Install(name, args)

    def installed() -> bool:
        return any(shutil.which(name) for name in aliases)

    for name, action in actions.items():
        setup(
            binary,
            section=section,
            action=name,
            need=need,
            enabled=action.available if isinstance(action, _Install) else None,
            done_when=installed if done_when is None else done_when,
        )(action)

    return _setup._group(list(actions.values()))
