"""Pick Paths, Yield Your Way."""

import json
from collections.abc import Callable, Sequence
from dataclasses import dataclass, field
from functools import cache

from ._decisions import decision_path, save

__all__ = [
    "execute",
    "execute_interactively",
    "need_first",
    "predicate",
    "skip_when",
    "when",
]

type Context = dict[str, object]
type Predicate = Callable[[Context], bool]
type Task = Callable[[Context], None]


@dataclass
class _Rule:
    conditions: list[Predicate] = field(default_factory=list)
    alternatives: tuple[Task, ...] = ()
    skip: list[Predicate] = field(default_factory=list)
    ask: bool = False


_rules: dict[Task, _Rule] = {}


def predicate(check: Predicate) -> Predicate:
    """Mark a boolean check without registering it as a task."""
    return check


def when(
    *,
    enabled: Predicate | None = None,
    disabled: Predicate | None = None,
    enabled_any: Sequence[Predicate] = (),
) -> Callable[[Task], Task]:
    """Require all supplied conditions. A disabled match vetoes the task."""

    def matches(ctx: Context) -> bool:
        return (
            (disabled is None or not disabled(ctx))
            and (enabled is None or enabled(ctx))
            and (not enabled_any or any(check(ctx) for check in enabled_any))
        )

    def register(task: Task) -> Task:
        _rules.setdefault(task, _Rule()).conditions.append(matches)
        return task

    return register


def skip_when(done: Predicate) -> Callable[[Task], Task]:
    """Treat this task and its prerequisites as satisfied when done is true."""

    def register(task: Task) -> Task:
        _rules.setdefault(task, _Rule()).skip.append(done)
        return task

    return register


def need_first(*alternatives: Task, ask: bool = False) -> Callable[[Task], Task]:
    """Use the first runnable alternative or ask during interactive planning."""
    if not alternatives:
        raise ValueError("need_first requires at least one task")

    def register(task: Task) -> Task:
        rule = _rules.setdefault(task, _Rule())
        if rule.alternatives:
            raise ValueError(f"{task.__name__} already has a need_first rule")
        rule.alternatives = alternatives
        rule.ask = ask
        return task

    return register


def _eligibility(ctx: Context) -> tuple[Callable[[Task], bool], set[Task]]:
    satisfied: set[Task] = set()
    visiting: set[Task] = set()

    @cache
    def eligible(task: Task) -> bool:
        if task in visiting:
            raise ValueError(f"Dependency cycle at {task.__name__}")
        rule = _rules.get(task, _Rule())
        if any(done(ctx) for done in rule.skip):
            satisfied.add(task)
            return True
        visiting.add(task)
        try:
            return all(check(ctx) for check in rule.conditions) and (
                not rule.alternatives or any(map(eligible, rule.alternatives))
            )
        finally:
            visiting.remove(task)

    return eligible, satisfied


def _key(task: Task) -> str:
    return f"{task.__module__}.{task.__qualname__}"


def _prompt(label: str, options: list[Task]) -> Task | None:
    choices = {str(i): task for i, task in enumerate(options, 1)}
    for number, task in choices.items():
        print(f"{number}. {task.__name__}")
    while True:
        try:
            answer = input(f"{label} (Enter to cancel): ").strip()
        except EOFError:
            return None
        if not answer:
            return None
        if answer in choices:
            return choices[answer]
        print("Enter a listed number.")


type Choose = Callable[[Task, list[Task]], Task | None]


def _plan(
    task: Task,
    eligible: Callable[[Task], bool],
    satisfied: set[Task],
    choose: Choose | None = None,
) -> list[Task] | None:
    chain: list[Task] = []
    while task not in satisfied:
        chain.append(task)
        rule = _rules.get(task)
        if not rule or not rule.alternatives:
            break
        if rule.ask and choose:
            options = list(filter(eligible, rule.alternatives))
            selected = choose(task, options) if len(options) > 1 else options[0]
            if selected is None:
                return None
        else:
            selected = next(filter(eligible, rule.alternatives))
        if selected in chain:
            raise ValueError(f"Dependency cycle at {selected.__name__}")
        task = selected
    return chain[::-1]


def execute(task: Task, ctx: Context | None = None) -> None:
    """Run the first eligible path without prompting."""
    if ctx is None:
        ctx = {}
    eligible, satisfied = _eligibility(ctx)
    if not eligible(task):
        raise ValueError(f"No eligible path for {task.__name__}")
    for step in _plan(task, eligible, satisfied) or ():
        step(ctx)


def execute_interactively(ctx: Context | None = None) -> None:
    """Collect choices before running any step. Resume interrupted decisions."""
    if ctx is None:
        ctx = {}
    eligible, satisfied = _eligibility(ctx)
    dependencies = {dep for rule in _rules.values() for dep in rule.alternatives}
    roots = [task for task in _rules if task not in dependencies and eligible(task)]
    if not roots:
        print("No eligible tasks.")
        return

    path = decision_path()
    decisions: dict[str, str] = json.loads(path.read_text()) if path.exists() else {}

    def choose(parent: Task, options: list[Task]) -> Task | None:
        key = _key(parent)
        for option in options:
            if decisions.get(key) == _key(option):
                print(f"Resuming {parent.__name__} with {option.__name__}")
                return option
        selected = _prompt(f"Choose for {parent.__name__}", options)
        if selected:
            decisions[key] = _key(selected)
            save(path, decisions)
        return selected

    plan: list[Task] = []
    for root in roots:
        steps = _plan(root, eligible, satisfied, choose)
        if steps is None:
            return
        plan.extend(steps)
        satisfied.update(steps)

    for step in plan:
        step(ctx)
    path.unlink(missing_ok=True)
