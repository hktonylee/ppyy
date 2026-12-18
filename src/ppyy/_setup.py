"""Task declarations and stable identities for picker rows and actions."""

from dataclasses import dataclass, field
from pathlib import Path
from typing import (
    Callable,
    Dict,
    List,
    Mapping,
    Optional,
    Sequence,
    Tuple,
    TypeVar,
    Union,
)

Predicate = Callable[[], bool]
Action = Callable[[], object]


@dataclass(eq=False)
class _Row:
    key: str
    label: str


@dataclass(eq=False)
class _Action:
    parent: str
    name: str
    run: Action
    once: bool = False


Task = Union[Action, _Row, _Action]
_SKIP = _Row("skip", "skip")
_T = TypeVar("_T", bound=Task)


@dataclass
class _Setup:
    conditions: List[Predicate] = field(default_factory=list)
    need: Tuple[Task, ...] = ()
    need_first: Tuple[Task, ...] = ()
    done_when: List[Predicate] = field(default_factory=list)
    ask: bool = False
    optional: bool = False
    section: Optional[str] = None
    action: Optional[str] = None
    label: Optional[str] = None
    key: Optional[str] = None


_setups: Dict[Task, _Setup] = {}


_Exports = TypeVar("_Exports")
_sections: List[Tuple[str, Predicate]] = []


def _section_path(name: Optional[str]) -> Optional[str]:
    if name is None:
        return _sections[-1][0] if _sections else None
    parts = [part.strip() for part in name.split("/")]
    if not all(parts):
        raise ValueError("Section names cannot be empty")
    return "/".join(parts)


def _availability(
    enabled: Optional[Predicate] = None,
    disabled: Optional[Predicate] = None,
    enabled_any: Sequence[Predicate] = (),
    enabled_all: Sequence[Predicate] = (),
    disabled_any: Sequence[Predicate] = (),
    disabled_all: Sequence[Predicate] = (),
) -> Predicate:
    def matches() -> bool:
        return (
            (disabled is None or not disabled())
            and not any(check() for check in disabled_any)
            and not (disabled_all and all(check() for check in disabled_all))
            and (enabled is None or enabled())
            and (not enabled_any or any(check() for check in enabled_any))
            and all(check() for check in enabled_all)
        )

    return matches


def setup_section(
    name: str,
    *,
    enabled: Optional[Predicate] = None,
    disabled: Optional[Predicate] = None,
    enabled_any: Sequence[Predicate] = (),
    enabled_all: Sequence[Predicate] = (),
    disabled_any: Sequence[Predicate] = (),
    disabled_all: Sequence[Predicate] = (),
) -> Callable[[Callable[[], _Exports]], _Exports]:
    """Run the declaration immediately, even when the section is disabled.

    Conditions apply to registered tasks. The decorated name receives the
    declaration's return value.
    """
    matches = _availability(
        enabled, disabled, enabled_any, enabled_all, disabled_any, disabled_all
    )

    def register(declare: Callable[[], _Exports]) -> _Exports:
        path = _section_path(name)
        assert path is not None
        if _sections:
            path = f"{_sections[-1][0]}/{path}"
        _sections.append((path, matches))
        try:
            return declare()
        finally:
            _sections.pop()

    return register


def setup(
    label: Optional[str] = None,
    *,
    section: Optional[str] = None,
    need: Sequence[Optional[Task]] = (),
    need_first: Optional[Sequence[Task]] = None,
    ask: bool = False,
    action: Optional[str] = None,
    once: bool = False,
    key: Optional[str] = None,
    done_when: Optional[Predicate] = None,
    enabled: Optional[Predicate] = None,
    disabled: Optional[Predicate] = None,
    enabled_any: Sequence[Predicate] = (),
    enabled_all: Sequence[Predicate] = (),
    disabled_any: Sequence[Predicate] = (),
    disabled_all: Sequence[Predicate] = (),
) -> Callable[[_T], _T]:
    """Declare prerequisites, conditions, completion and picker choices together."""
    if need_first is not None and not need_first:
        raise ValueError("need_first requires at least one task")
    section = _section_path(section)
    if (label or action) and not section:
        raise ValueError("Picker labels and actions require a section")
    if action == "skip":
        raise ValueError("skip is reserved for the picker")
    if action and need_first:
        raise ValueError("Use action or need_first for a picker row")

    # A helper can return None when it cannot offer the required operation.
    required = tuple(dep for dep in need if dep is not None)
    matches = _availability(
        enabled, disabled, enabled_any, enabled_all, disabled_any, disabled_all
    )
    conditions = [check for _, check in _sections]
    conditions.append(matches if len(required) == len(need) else lambda: False)

    def register(fn: _T) -> _T:
        spec = _setups.setdefault(fn, _Setup())
        spec.conditions.extend(conditions)
        spec.need += required
        if done_when is not None:
            spec.done_when.append(done_when)
        if section or need_first:
            if spec.need_first:
                raise ValueError(f"{_name(fn)} already has a need_first rule")
            spec.section = section
            spec.need_first = tuple(need_first or ())
            spec.ask = ask
            if section and (label or not need_first):
                name = label or _name(fn)
                spec.label = name
                spec.key = key or name
                spec.optional = spec.ask = True
                if not need_first:
                    spec.action = action or "run"
                    assert callable(fn)
                    spec.need_first = (_Action(_key(fn), spec.action, fn, once=once),)
        return fn

    return register


def _key(task: Task) -> str:
    if isinstance(task, _Action):
        return task.name
    if isinstance(task, _Row):
        return task.key
    spec = _setups.get(task)
    if spec and spec.key:
        return f"{spec.section} / {spec.key}"
    if task.__module__ == "__main__":
        return task.__qualname__
    return f"{task.__module__}.{task.__qualname__}"


def _name(task: Task) -> str:
    if isinstance(task, _Action):
        return task.name
    if isinstance(task, _Row):
        label = task.label
    else:
        spec = _setups.get(task)
        label = (spec and spec.label) or task.__name__
    return label if len(label) <= 34 else Path(label).name


def prerequisite(label: str, check: Predicate) -> Task:
    """Require a live condition without adding a picker action."""
    task = _Row(label, label)
    _setups[task] = _Setup(conditions=[check], done_when=[check])
    return task


def item(
    label: str,
    *,
    section: Optional[str] = None,
    done: Optional[Union[bool, Predicate]] = None,
    need: Sequence[Optional[Task]] = (),
    action_needs: Optional[Mapping[str, Task]] = None,
    key: Optional[str] = None,
    **actions: Action,
) -> Optional[_Row]:
    """Register actions in preference order, with skip first."""
    tasks = []
    for name, action in actions.items():
        required = [*need]
        if action_needs and name in action_needs:
            required.append(action_needs[name])

        @setup(
            label,
            section=section,
            key=key,
            action=name,
            need=required,
            done_when=done if callable(done) or done is None else lambda: done,
        )
        def run(action: Action = action) -> None:
            action()

        tasks.append(run)

    return _group(tasks)


def _group(tasks: Sequence[Action]) -> Optional[_Row]:
    """Keep helper choices together even for non-interactive execute()."""
    if not tasks:
        return None
    row = _combine(tasks, _setups)
    for task in tasks:
        del _setups[task]
    return row


def _combine(tasks: Sequence[Task], grouped: Dict[Task, _Setup]) -> _Row:
    key = _key(tasks[0])
    row = _Row(key, _name(tasks[0]))
    first = _setups[tasks[0]]
    group = _Setup(section=first.section, label=first.label, optional=True, ask=True)
    grouped[row] = group
    actions_with_checks = []
    for task in tasks:
        spec = _setups[task]
        name = spec.action
        if not name:
            raise ValueError(f"Cannot combine need_first with other rows for {key}")
        if any(_name(option) == name for option in group.need_first):
            raise ValueError(f"Duplicate action {name} for {key}")
        option = spec.need_first[0]
        group.need_first += (option,)
        grouped[option] = _Setup(
            conditions=spec.conditions,
            need=spec.need,
            done_when=group.done_when,
        )
        if spec.done_when:
            actions_with_checks.append(spec)

    def completed() -> bool:
        # Actions can share a predicate. Recheck it on each execution step.
        seen = set()
        for spec in actions_with_checks:
            if not all(enabled() for enabled in spec.conditions):
                continue
            for check in spec.done_when:
                if id(check) in seen:
                    continue
                seen.add(id(check))
                if check():
                    return True
        return False

    if actions_with_checks:
        group.done_when.append(completed)
    return row
