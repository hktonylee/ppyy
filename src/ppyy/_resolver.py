"""Check prerequisites, plan dependencies and execute selected actions."""

from dataclasses import replace
from functools import lru_cache
from typing import Callable, Dict, List, Optional, Sequence, Set, Tuple

from . import _setup, packages
from ._setup import Task, _Action, _key, _name, _Row, _Setup


def _eligibility(
    setups: Optional[Dict[Task, _Setup]] = None,
) -> Tuple[Callable[[Task], bool], Set[Task]]:
    if setups is None:
        setups = packages._resolve(_setup._setups)
    satisfied: Set[Task] = set()
    visiting: Set[Task] = set()

    @lru_cache(maxsize=None)
    def eligible(task: Task) -> bool:
        if task in visiting:
            raise ValueError(f"Dependency cycle at {_name(task)}")
        spec = setups.get(task, _Setup())
        if spec.optional and not all(check() for check in spec.conditions):
            return False
        if any(done() for done in spec.done_when):
            satisfied.add(task)
            return True
        visiting.add(task)
        try:
            return (
                (spec.optional or all(check() for check in spec.conditions))
                and all(map(eligible, spec.need))
                and (not spec.need_first or any(map(eligible, spec.need_first)))
            )
        finally:
            visiting.remove(task)

    return eligible, satisfied


Choose = Callable[[Task, List[Task]], Optional[Task]]


def _plan(
    roots: Sequence[Task],
    eligible: Callable[[Task], bool],
    satisfied: Set[Task],
    graph: Dict[Task, List[Task]],
    setups: Dict[Task, _Setup],
    choose: Optional[Choose] = None,
) -> Optional[List[Task]]:
    steps: List[Task] = []
    planned: Set[Task] = set()
    active: Set[Task] = set()

    def visit(task: Task) -> bool:
        if task in active:
            raise ValueError(f"Dependency cycle at {_name(task)}")
        if task in planned:
            return True
        planned.add(task)
        if task in satisfied:
            return True

        active.add(task)
        spec = setups.get(task, _Setup())
        dependencies = list(spec.need)
        graph[task] = dependencies
        for dependency in spec.need:
            if not visit(dependency):
                return False
        if spec.need_first:
            if spec.ask and choose:
                options = list(filter(eligible, spec.need_first))
                selected = (
                    choose(task, options)
                    if spec.optional or len(options) > 1
                    else options[0]
                )
                if selected is None:
                    return False
            else:
                selected = next(filter(eligible, spec.need_first))
            dependencies.append(selected)
            if not visit(selected):
                return False
        active.remove(task)
        steps.append(task)
        return True

    return steps if all(map(visit, roots)) else None


def _run_plan(
    roots: Sequence[Task],
    graph: Dict[Task, List[Task]],
    setups: Dict[Task, _Setup],
    consumed: Optional[Callable[[str], None]] = None,
) -> None:
    """Run the reviewed choices, skipping work completed since planning."""
    visited: Set[Task] = set()

    def visit(task: Task) -> None:
        if task in visited or task not in graph:
            return
        visited.add(task)
        checks = setups.get(task, _Setup()).done_when
        for dependency in graph[task]:
            if any(check() for check in checks):
                return
            visit(dependency)
        if any(check() for check in checks):
            return
        if isinstance(task, _Action):
            print(f"{task.parent} → {task.name}", flush=True)
            task.run()
            if task.once and consumed:
                consumed(task.parent)
        elif callable(task) and not setups.get(task, _Setup()).action:
            task()

    for root in roots:
        visit(root)


def execute(task: Task) -> None:
    """Run the first eligible path without prompting."""
    setups = packages._resolve(_setup._setups)
    eligible, satisfied = _eligibility(setups)
    if not eligible(task):
        raise ValueError(f"No eligible path for {_name(task)}")
    graph: Dict[Task, List[Task]] = {}
    _plan([task], eligible, satisfied, graph, setups)
    _run_plan([task], graph, setups)


def _picker_setups() -> Dict[Task, _Setup]:
    """Combine declarations for display without changing direct calls or execute()."""
    rows: Dict[str, List[Task]] = {}
    for task, spec in _setup._setups.items():
        if spec.optional:
            rows.setdefault(_key(task), []).append(task)

    aliases: Dict[Task, Task] = {}
    grouped: Dict[Task, _Setup] = {}
    for key, tasks in rows.items():
        if len(tasks) == 1:
            continue
        row = _Row(key, _name(tasks[0]))
        first = _setup._setups[tasks[0]]
        group = _Setup(
            section=first.section, label=first.label, optional=True, ask=True
        )
        grouped[row] = group
        for task in tasks:
            spec = _setup._setups[task]
            name = spec.action
            if not name:
                raise ValueError(f"Cannot combine need_first with other rows for {key}")
            if any(_name(option) == name for option in group.need_first):
                raise ValueError(f"Duplicate action {name} for {key}")
            aliases[task] = row
            option = spec.need_first[0]
            group.need_first += (option,)
            grouped[option] = _Setup(
                conditions=spec.conditions,
                need=spec.need,
                done_when=group.done_when,
            )
            if spec.done_when:
                group.done_when.append(spec.completed_if_enabled)

    if not aliases:
        return _setup._setups

    def remap(tasks: Tuple[Task, ...]) -> Tuple[Task, ...]:
        return tuple(aliases.get(task, task) for task in tasks)

    # Replacing a key preserves the first declaration's position.
    result = {aliases.get(task, task): spec for task, spec in _setup._setups.items()}
    result.update(grouped)
    return {
        task: replace(spec, need=remap(spec.need), need_first=remap(spec.need_first))
        for task, spec in result.items()
    }
