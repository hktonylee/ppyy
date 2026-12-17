"""Check prerequisites, plan dependencies and execute selected actions."""

from dataclasses import replace
from functools import lru_cache
from typing import Callable, Dict, List, Optional, Sequence, Set, Tuple

from . import _setup, packages
from ._setup import _SKIP, Task, _Action, _key, _name, _Setup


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
    reconsider: Optional[Callable[[_Action, List[Task]], Optional[Task]]] = None,
) -> bool:
    """Recheck live predicates. Cancel before running any unreviewed action."""
    visited: Set[Task] = set()

    def available(task: Task) -> bool:
        return all(check() for check in setups.get(task, _Setup()).conditions)

    def perform(parent: Task, action: _Action) -> bool:
        while not available(parent) or not available(action):
            if reconsider is None:
                raise ValueError(
                    f"Action no longer available: {action.parent} → {action.name}"
                )
            # Never implicitly add prerequisites from an unreviewed branch.
            options: List[Task] = [
                option
                for option in setups[parent].need_first
                if isinstance(option, _Action)
                and option is not action
                and available(parent)
                and available(option)
                and all(dep in visited for dep in setups.get(option, _Setup()).need)
            ]
            selected = reconsider(action, options)
            if selected is None:
                return False
            if selected is _SKIP:
                return True
            assert isinstance(selected, _Action)
            action = selected
            if any(check() for check in setups[parent].done_when):
                return True
        print(f"{action.parent} → {action.name}", flush=True)
        action.run()
        if action.once and consumed:
            consumed(action.parent)
        return True

    def visit(task: Task, parent: Optional[Task] = None) -> bool:
        if task in visited or task not in graph:
            return True
        visited.add(task)
        spec = setups.get(task, _Setup())
        for dependency in graph[task]:
            if any(check() for check in spec.done_when):
                return True
            if isinstance(task, _Action) and not available(task):
                break
            if not visit(dependency, task):
                return False
        if any(check() for check in spec.done_when):
            return True
        if isinstance(task, _Action):
            assert parent is not None
            return perform(parent, task)
        if callable(task) and not spec.action:
            task()
        return True

    return all(visit(root) for root in roots)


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
    for tasks in rows.values():
        if len(tasks) == 1:
            continue
        row = _setup._combine(tasks, grouped)
        for task in tasks:
            aliases[task] = row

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
