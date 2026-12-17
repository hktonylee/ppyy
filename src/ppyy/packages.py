"""Declare package managers and per-package installation choices."""

import shutil
from dataclasses import dataclass
from functools import partial
from typing import Callable, Dict, List, Optional, Sequence, Tuple, TypeVar

import ppyy

from ._items import Action

_Installer = TypeVar("_Installer", bound=Callable[..., object])


@dataclass
class _Manager:
    install: Callable[..., object]
    need: Tuple[str, ...]
    conditions: List["ppyy.Predicate"]

    def available(self) -> bool:
        return all(check() for check in self.conditions)


_managers: Dict[str, _Manager] = {}


def package_manager(
    name: str,
    *,
    need: Sequence[str] = (),
    enabled: Optional["ppyy.Predicate"] = None,
    disabled: Optional["ppyy.Predicate"] = None,
    enabled_any: Sequence["ppyy.Predicate"] = (),
    enabled_all: Sequence["ppyy.Predicate"] = (),
    disabled_any: Sequence["ppyy.Predicate"] = (),
    disabled_all: Sequence["ppyy.Predicate"] = (),
) -> Callable[[_Installer], _Installer]:
    """Register an installer whose prerequisites are setup labels."""
    matches = ppyy._availability(
        enabled, disabled, enabled_any, enabled_all, disabled_any, disabled_all
    )

    def register(install: _Installer) -> _Installer:
        if name in _managers:
            raise ValueError(f"Duplicate package manager: {name}")
        conditions = [check for _, check in ppyy._sections]
        _managers[name] = _Manager(install, tuple(need), conditions + [matches])
        return install

    return register


def _resolve(
    setups: Dict["ppyy.Task", "ppyy._Setup"],
) -> Dict["ppyy.Task", "ppyy._Setup"]:
    """Resolve managers after all sections and package choices are registered."""
    labels: Dict[str, List[ppyy.Task]] = {}
    for task, spec in setups.items():
        if spec.label:
            labels.setdefault(spec.label, []).append(task)

    result = setups.copy()
    for option, spec in setups.items():
        if spec.manager is None:
            continue
        manager = _managers.get(spec.manager)
        if manager is None:
            raise ValueError(f"Unknown package manager: {spec.manager}")
        required = []
        for label in manager.need:
            matches = labels.get(label, [])
            if len(matches) != 1:
                raise ValueError(
                    f"Manager {spec.manager} requires a unique setup label "
                    f"{label!r}, found {len(matches)}"
                )
            required.append(matches[0])
        result[option] = ppyy._Setup(
            need=tuple(required), conditions=manager.conditions
        )
    return result


def _install(name: str, args: Tuple[str, ...]) -> None:
    _managers[name].install(*args)


def package(
    binary: str,
    *,
    section: Optional[str] = None,
    need: Sequence[Optional["ppyy.Task"]] = (),
    **methods: object,
) -> Optional["ppyy.Task"]:
    """Offer managers in keyword order. Ellipsis uses the first binary alias."""
    aliases = binary.split(",")
    actions: Dict[str, Action] = {}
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
        actions[name] = partial(_install, name, args)

    installed = any(shutil.which(name) for name in aliases)
    row = ppyy.item(
        binary,
        section=section,
        done=installed,
        need=need,
        action_needs=None,
        **actions,
    )
    if row:
        spec = ppyy._setups[row]
        # A completed row bypasses its prerequisites, but still needs a
        # platform-appropriate method to belong in the picker.
        if installed and not any(callable(value) for value in methods.values()):
            spec.conditions.append(
                lambda: any(_managers[key].available() for key in methods)
            )
        for option in spec.need_first:
            name = option.__name__
            if not callable(methods[name]):
                ppyy._setups[option] = ppyy._Setup(manager=name)
    return row
