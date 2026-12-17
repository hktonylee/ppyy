"""Pick Paths, Yield Your Way."""

import curses
import inspect
import os
import subprocess
import sys
from contextlib import suppress
from dataclasses import dataclass, field, replace
from functools import lru_cache, partial, wraps
from pathlib import Path
from typing import (
    Any,
    Callable,
    Dict,
    Iterator,
    List,
    Optional,
    Sequence,
    Set,
    Tuple,
    TypeVar,
    Union,
    cast,
)

from . import _items
from ._decisions import decision_path, load, save
from ._items import item
from ._picker import Row, pick

__all__ = [
    "command",
    "execute",
    "execute_interactively",
    "item",
    "predicate",
    "run",
    "setup",
]

Context = Dict[str, object]
Predicate = Callable[[Context], bool]
Task = Callable[[Context], None]
_Function = TypeVar(
    "_Function", bound=Union[Callable[..., None], Callable[[], Iterator[object]]]
)
_Arg = Union[str, bytes, "os.PathLike[str]", "os.PathLike[bytes]"]


def run(*args: _Arg, **kwargs: Any) -> "subprocess.CompletedProcess[Any]":
    """Run a command immediately and raise on nonzero exit."""
    if sys.version_info < (3, 7):
        if "text" in kwargs:
            kwargs["universal_newlines"] = kwargs.pop("text")
        if kwargs.pop("capture_output", False):
            if kwargs.get("stdout") is not None or kwargs.get("stderr") is not None:
                raise ValueError("stdout and stderr cannot be used with capture_output")
            kwargs["stdout"] = kwargs["stderr"] = subprocess.PIPE
    return subprocess.run(args, check=True, **kwargs)


def command(*args: _Arg) -> Callable[[], "subprocess.CompletedProcess[Any]"]:
    """Return a zero-argument callable that runs the command when invoked."""
    return partial(run, *args)


@dataclass
class _Rule:
    conditions: List[Predicate] = field(default_factory=list)
    required: Tuple[Task, ...] = ()
    alternatives: Tuple[Task, ...] = ()
    completion_checks: List[Predicate] = field(default_factory=list)
    ask: bool = False
    optional: bool = False
    section: Optional[str] = None
    action: Optional[str] = None

    def completed_if_enabled(self, ctx: Context) -> bool:
        return all(check(ctx) for check in self.conditions) and any(
            done(ctx) for done in self.completion_checks
        )


_rules: Dict[Task, _Rule] = {}


def predicate(check: Predicate) -> Predicate:
    """Mark a boolean check without registering it as a task."""
    return check


def setup(
    section: Optional[str] = None,
    label: Optional[str] = None,
    *,
    need: Sequence[Optional[Task]] = (),
    need_first: Optional[Sequence[Task]] = None,
    ask: bool = False,
    action: Optional[str] = None,
    done_when: Optional[Predicate] = None,
    enabled: Optional[Predicate] = None,
    disabled: Optional[Predicate] = None,
    enabled_any: Sequence[Predicate] = (),
    enabled_all: Sequence[Predicate] = (),
    disabled_any: Sequence[Predicate] = (),
    disabled_all: Sequence[Predicate] = (),
) -> Callable[[_Function], _Function]:
    """Declare prerequisites, conditions, completion and picker choices together."""
    if need_first is not None and not need_first:
        raise ValueError("need_first requires at least one task")
    if section:
        parts = [part.strip() for part in section.split("/")]
        if not all(parts):
            raise ValueError("Section names cannot be empty")
        section = "/".join(parts)
    if (label or action) and not section:
        raise ValueError("Picker labels and actions require a section")
    if action == "skip":
        raise ValueError("skip is reserved for the picker")
    if action and need_first:
        raise ValueError("Use action or need_first for a picker row")

    # A helper can return None when it cannot offer the required operation.
    required = tuple(dep for dep in need if dep is not None)
    available = len(required) == len(need)

    def matches(ctx: Context) -> bool:
        return (
            available
            and (disabled is None or not disabled(ctx))
            and not any(check(ctx) for check in disabled_any)
            and not (disabled_all and all(check(ctx) for check in disabled_all))
            and (enabled is None or enabled(ctx))
            and (not enabled_any or any(check(ctx) for check in enabled_any))
            and all(check(ctx) for check in enabled_all)
        )

    def register(task: _Function) -> _Function:
        no_args = not inspect.signature(task).parameters
        if no_args and (section or need or need_first or done_when):

            @wraps(task)
            def invoke(ctx: Optional[Context] = None) -> None:
                task()

            fn: Task = invoke
        elif no_args:
            if inspect.isgeneratorfunction(task):

                @wraps(task)
                def guarded_generator() -> Iterator[object]:
                    if matches({}):
                        yield from task()

                return cast(_Function, guarded_generator)

            @wraps(task)
            def guarded() -> None:
                if matches({}):
                    task()

            return cast(_Function, guarded)

        else:
            fn = cast(Task, task)
        rule = _rules.setdefault(fn, _Rule())
        rule.conditions.append(matches)
        rule.required += required
        if done_when is not None:
            rule.completion_checks.append(done_when)
        if section or need_first:
            if rule.alternatives:
                raise ValueError(f"{fn.__name__} already has a need_first rule")
            rule.section = section
            rule.alternatives = tuple(need_first or ())
            rule.ask = ask
            if section and (label or not need_first):
                name = label or fn.__name__
                _items.name_row(fn, section, name)
                rule.optional = rule.ask = True
                if not need_first:
                    rule.action = action or "run"
                    rule.alternatives = (
                        _items.alternative(
                            f"{section} / {name}", rule.action, lambda: None
                        ),
                    )
        return cast(_Function, fn)

    return register


def _eligibility(
    ctx: Context, rules: Optional[Dict[Task, _Rule]] = None
) -> Tuple[Callable[[Task], bool], Set[Task]]:
    if rules is None:
        rules = _rules
    satisfied: Set[Task] = set()
    visiting: Set[Task] = set()

    @lru_cache(maxsize=None)
    def eligible(task: Task) -> bool:
        if task in visiting:
            raise ValueError(f"Dependency cycle at {task.__name__}")
        rule = rules.get(task, _Rule())
        if rule.optional and not all(check(ctx) for check in rule.conditions):
            return False
        if any(done(ctx) for done in rule.completion_checks):
            satisfied.add(task)
            return True
        visiting.add(task)
        try:
            return (
                (rule.optional or all(check(ctx) for check in rule.conditions))
                and all(map(eligible, rule.required))
                and (not rule.alternatives or any(map(eligible, rule.alternatives)))
            )
        finally:
            visiting.remove(task)

    return eligible, satisfied


def _key(task: Task) -> str:
    if task.__module__ == "__main__":
        return task.__qualname__
    return f"{task.__module__}.{task.__qualname__}"


def _prompt(label: str, options: List[Task]) -> Optional[Task]:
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


Choose = Callable[[Task, List[Task]], Optional[Task]]


def _plan(
    roots: Sequence[Task],
    eligible: Callable[[Task], bool],
    satisfied: Set[Task],
    graph: Dict[Task, List[Task]],
    rules: Dict[Task, _Rule],
    choose: Optional[Choose] = None,
) -> Optional[List[Task]]:
    steps: List[Task] = []
    planned: Set[Task] = set()
    active: Set[Task] = set()

    def visit(task: Task) -> bool:
        if task in active:
            raise ValueError(f"Dependency cycle at {task.__name__}")
        if task in planned:
            return True
        planned.add(task)
        if task in satisfied:
            return True

        active.add(task)
        rule = rules.get(task, _Rule())
        dependencies = list(rule.required)
        graph[task] = dependencies
        for dependency in rule.required:
            if not visit(dependency):
                return False
        if rule.alternatives:
            if rule.ask and choose:
                options = list(filter(eligible, rule.alternatives))
                selected = (
                    choose(task, options)
                    if rule.optional or len(options) > 1
                    else options[0]
                )
                if selected is None:
                    return False
            else:
                selected = next(filter(eligible, rule.alternatives))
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
    ctx: Context,
    rules: Dict[Task, _Rule],
) -> None:
    """Run the reviewed choices, skipping work completed since planning."""
    visited: Set[Task] = set()

    def visit(task: Task) -> None:
        if task in visited or task not in graph:
            return
        visited.add(task)
        checks = rules.get(task, _Rule()).completion_checks
        for dependency in graph[task]:
            if any(check(ctx) for check in checks):
                return
            visit(dependency)
        if not any(check(ctx) for check in checks):
            task(ctx)

    for root in roots:
        visit(root)


def execute(task: Task, ctx: Optional[Context] = None) -> None:
    """Run the first eligible path without prompting."""
    if ctx is None:
        ctx = {}
    eligible, satisfied = _eligibility(ctx)
    if not eligible(task):
        raise ValueError(f"No eligible path for {task.__name__}")
    graph: Dict[Task, List[Task]] = {}
    _plan([task], eligible, satisfied, graph, _rules)
    _run_plan([task], graph, ctx, _rules)


def _picker_rules() -> Dict[Task, _Rule]:
    """Combine declarations for display without changing direct calls or execute()."""
    rows: Dict[str, List[Task]] = {}
    for task, rule in _rules.items():
        if rule.optional:
            rows.setdefault(_key(task), []).append(task)

    aliases: Dict[Task, Task] = {}
    grouped: Dict[Task, _Rule] = {}
    for key, tasks in rows.items():
        if len(tasks) == 1:
            continue
        row = _items.action_row(key, tasks[0].__name__)
        group = _Rule(section=_rules[tasks[0]].section, optional=True, ask=True)
        grouped[row] = group
        for task in tasks:
            rule = _rules[task]
            name = rule.action
            if not name:
                raise ValueError(f"Cannot combine need_first with other rows for {key}")
            if any(option.__name__ == name for option in group.alternatives):
                raise ValueError(f"Duplicate action {name} for {key}")
            aliases[task] = row
            option = _items.action_task(key, name, task)
            group.alternatives += (option,)
            grouped[option] = _Rule(
                conditions=rule.conditions,
                required=rule.required,
                completion_checks=group.completion_checks,
            )
            if rule.completion_checks:
                group.completion_checks.append(rule.completed_if_enabled)

    if not aliases:
        return _rules

    def remap(tasks: Tuple[Task, ...]) -> Tuple[Task, ...]:
        return tuple(aliases.get(task, task) for task in tasks)

    # Replacing a key preserves the first declaration's position.
    result = {aliases.get(task, task): rule for task, rule in _rules.items()}
    result.update(grouped)
    return {
        task: replace(
            rule, required=remap(rule.required), alternatives=remap(rule.alternatives)
        )
        for task, rule in result.items()
    }


def execute_interactively(
    ctx: Optional[Context] = None, *, state_path: Optional[Path] = None
) -> None:
    """Collect choices before running any step. Resume interrupted decisions."""
    if ctx is None:
        ctx = {}
    rules = _picker_rules()
    eligible, satisfied = _eligibility(ctx, rules)
    dependencies = {
        dep for rule in rules.values() for dep in rule.required + rule.alternatives
    }
    roots = [
        task
        for task in rules
        if (rules[task].optional or task not in dependencies) and eligible(task)
    ]
    if not roots:
        print("No eligible tasks.")
        return

    path = decision_path() if state_path is None else state_path
    reused = False
    decisions = load(path)

    def choose(parent: Task, options: List[Task]) -> Optional[Task]:
        nonlocal reused
        key = _key(parent)
        for option in options:
            if decisions.get(key) == _key(option):
                reused = True
                print(f"Resuming {parent.__name__} with {option.__name__}")
                return option
        name = parent.__name__
        section = rules[parent].section
        if section:
            name = f"{section} / {name}"
        selected = _prompt(f"Choose for {name}", options)
        if selected:
            decisions[key] = _key(selected)
            save(path, decisions)
        return selected

    active: List[Task] = []
    plan: List[Task] = []
    graph: Dict[Task, List[Task]] = {}
    automatic: Dict[str, str] = {}

    def build(selector: Choose) -> bool:
        graph.clear()
        automatic.clear()
        skipped: Set[Task] = set()
        selections: Dict[Task, Task] = {}
        for task in roots:
            rule = rules[task]
            if rule.optional and task not in satisfied:
                options = list(filter(eligible, rule.alternatives))
                choice = selector(task, [_items.skip] + options)
                if choice is None:
                    return False
                if choice is _items.skip:
                    skipped.add(task)
                else:
                    selections[task] = choice

        def resolve(task: Task, options: List[Task]) -> Optional[Task]:
            if task in skipped:
                # A selected action needs this previously skipped prerequisite.
                selected = options[0]
                automatic[_key(task)] = _key(selected)
                if interactive:
                    choices[task] = ([_items.skip] + options, 1)
                else:
                    print(f"Required: {task.__name__} → {selected.__name__}")
                return selected
            return selections.get(task) or selector(task, options)

        active[:] = [task for task in roots if task not in skipped]
        steps = _plan(active, eligible, satisfied, graph, rules, resolve)
        if steps is None:
            return False
        plan[:] = steps
        return True

    interactive = sys.stdin.isatty() and sys.stdout.isatty()
    if interactive:
        choices: Dict[Task, Tuple[List[Task], int]] = {}

        def preview(parent: Task, options: List[Task]) -> Task:
            key = _key(parent)
            selected = next(
                (task for task in options if _key(task) == decisions.get(key)),
                options[0],
            )
            choices[parent] = (options, options.index(selected))
            decisions[key] = _key(selected)
            return selected

        targets: List[Union[Task, str]] = []
        groups: Dict[str, List[Task]] = {}

        def visible() -> Iterator[Tuple[Task, int]]:
            # Show optional prerequisites once, in their own sections.
            seen: Set[Task] = set()

            def walk(task: Task, depth: int) -> Iterator[Tuple[Task, int]]:
                seen.add(task)
                yield task, depth
                for child in graph.get(task, ()):
                    if child not in seen and not rules.get(child, _Rule()).optional:
                        yield from walk(child, depth + 1)

            for root in roots:
                yield from walk(root, 0)

        def review() -> List[Row]:
            choices.clear()
            build(preview)
            targets.clear()
            groups.clear()
            rows: List[Row] = []
            children: Dict[str, List[Union[Task, str]]] = {"": []}
            items: Dict[Union[Task, str], Row] = {}
            inline: Set[Task] = set()
            # Siblings inherit their parent's section and visible indentation.
            layout = {0: ("", 0)}
            for task, depth in visible():
                rule = rules.get(task, _Rule())
                section, indent = layout[depth]
                if task in inline and task not in choices:
                    layout[depth + 1] = (section, indent)
                    continue
                row = Row("  " * indent + task.__name__)
                if rule.completion_checks:
                    row.status = "✓" if task in satisfied else ""
                grouped = task in satisfied
                if task in choices:
                    options, row.selected = choices[task]
                    row.options = tuple(option.__name__ for option in options)
                    inline.add(options[row.selected])
                    grouped = (
                        grouped or rule.optional or options[0] is rule.alternatives[0]
                    )
                if rule.section and grouped:
                    section = ""
                    for part in rule.section.split("/"):
                        name = f"{section}/{part}" if section else part
                        if name not in groups:
                            groups[name] = []
                            children[section].append(name)
                            children[name] = []
                            items[name] = Row(part, header=True)
                        if row.options:
                            groups[name].append(task)
                        section = name
                layout[depth + 1] = (section, indent + 1)
                children[section].append(task)
                items[task] = row

            for name, members in groups.items():
                if not members:
                    continue
                states = {choices[task][1] != 0 for task in members}
                header = items[name]
                header.options = ("off", "on")
                if len(states) > 1:
                    header.options = ("off", "on", "mixed")
                    header.selected = 2
                else:
                    header.selected = int(True in states)

            def render(parent: str, indent: str) -> None:
                for target in children[parent]:
                    item = items[target]
                    item.label = indent + item.label
                    rows.append(item)
                    targets.append(target)
                    if isinstance(target, str):
                        render(target, indent + "  ")

            render("", "")
            return rows

        def change(index: int, selection: int) -> None:
            target = targets[index]
            if isinstance(target, str):
                for member in groups[target]:
                    options, current = choices[member]
                    selected = max(1, current) if selection else 0
                    decisions[_key(member)] = _key(options[selected])
            else:
                options, _ = choices[target]
                decisions[_key(target)] = _key(options[selection])
            if not selection:
                # Explicitly switching off a requirement also deselects its users.
                disabled = set(groups[target]) if isinstance(target, str) else {target}
                for task in plan:
                    if any(child in disabled for child in graph[task]):
                        disabled.add(task)
                        if rules.get(task, _Rule()).optional:
                            decisions[_key(task)] = _key(_items.skip)

        def persist() -> None:
            save(path, {**decisions, **automatic})

        if not curses.wrapper(pick, review, change, persist):
            return
        persist()
    elif not build(choose):
        return
    elif automatic or (state_path is not None and reused):
        prompt = (
            "Run with added prerequisites?" if automatic else "Run with saved choices?"
        )
        try:
            if input(prompt + " [y/N] ").strip().lower() not in {"y", "yes"}:
                return
        except EOFError:
            return
        if automatic:
            save(path, {**decisions, **automatic})

    _run_plan(active, graph, ctx, rules)
    if state_path is None:
        with suppress(FileNotFoundError):
            path.unlink()
