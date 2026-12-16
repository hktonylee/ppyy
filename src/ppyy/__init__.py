"""Pick Paths, Yield Your Way."""

import curses
import inspect
import os
import subprocess
import sys
from contextlib import suppress
from dataclasses import dataclass, field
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

from ._decisions import decision_path, load, save
from ._items import item
from ._picker import Row, pick

__all__ = [
    "command",
    "done_when",
    "execute",
    "execute_interactively",
    "item",
    "need_first",
    "predicate",
    "run",
    "setup",
    "when",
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
    section: Optional[str] = None


_rules: Dict[Task, _Rule] = {}


def predicate(check: Predicate) -> Predicate:
    """Mark a boolean check without registering it as a task."""
    return check


def when(
    *,
    enabled: Optional[Predicate] = None,
    disabled: Optional[Predicate] = None,
    enabled_any: Sequence[Predicate] = (),
    enabled_all: Sequence[Predicate] = (),
    disabled_any: Sequence[Predicate] = (),
    disabled_all: Sequence[Predicate] = (),
) -> Callable[[_Function], _Function]:
    """Guard a zero-argument helper or filter a task taking ctx."""

    def matches(ctx: Context) -> bool:
        return (
            (disabled is None or not disabled(ctx))
            and not any(check(ctx) for check in disabled_any)
            and not (disabled_all and all(check(ctx) for check in disabled_all))
            and (enabled is None or enabled(ctx))
            and (not enabled_any or any(check(ctx) for check in enabled_any))
            and all(check(ctx) for check in enabled_all)
        )

    def register(task: _Function) -> _Function:
        if not inspect.signature(task).parameters:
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

        _rules.setdefault(cast(Task, task), _Rule()).conditions.append(matches)
        return task

    return register


def done_when(done: Predicate) -> Callable[[Task], Task]:
    """Treat this task and its prerequisites as satisfied when done is true."""

    def register(task: Task) -> Task:
        _rules.setdefault(task, _Rule()).completion_checks.append(done)
        return task

    return register


def setup(*, need_all: Sequence[Task] = ()) -> Callable[[Task], Task]:
    """Require every listed task, in order, before running the decorated task."""

    def register(task: Task) -> Task:
        _rules.setdefault(task, _Rule()).required += tuple(need_all)
        return task

    return register


def need_first(
    *alternatives: Task,
    ask: bool = False,
    section: Optional[str] = None,
) -> Callable[[Task], Task]:
    """Use the first runnable alternative or ask during interactive planning.

    For selectable section items, supply a no-op as the first alternative.
    Separate nested section names with "/", e.g. "Tools/Python".
    """
    if not alternatives:
        raise ValueError("need_first requires at least one task")

    if section:
        parts = [part.strip() for part in section.split("/")]
        if not all(parts):
            raise ValueError("Section names cannot be empty")
        section = "/".join(parts)

    def register(task: Task) -> Task:
        rule = _rules.setdefault(task, _Rule())
        if rule.alternatives:
            raise ValueError(f"{task.__name__} already has a need_first rule")
        rule.alternatives = alternatives
        rule.ask = ask
        rule.section = section
        return task

    return register


def _eligibility(ctx: Context) -> Tuple[Callable[[Task], bool], Set[Task]]:
    satisfied: Set[Task] = set()
    visiting: Set[Task] = set()

    @lru_cache(maxsize=None)
    def eligible(task: Task) -> bool:
        if task in visiting:
            raise ValueError(f"Dependency cycle at {task.__name__}")
        rule = _rules.get(task, _Rule())
        if any(done(ctx) for done in rule.completion_checks):
            satisfied.add(task)
            return True
        visiting.add(task)
        try:
            return (
                all(check(ctx) for check in rule.conditions)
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
    finished: Callable[[Task], bool],
    choose: Optional[Choose] = None,
    visible: Optional[List[Tuple[Task, int]]] = None,
) -> Optional[List[Task]]:
    steps: List[Task] = []
    planned: Set[Task] = set()
    active: Set[Task] = set()

    def visit(task: Task, depth: int) -> bool:
        if task in active:
            raise ValueError(f"Dependency cycle at {task.__name__}")
        if task in planned:
            return True
        planned.add(task)
        if visible is not None:
            visible.append((task, depth))
        if finished(task):
            return True

        active.add(task)
        rule = _rules.get(task, _Rule())
        for dependency in rule.required:
            if not visit(dependency, depth + 1):
                return False
        if rule.alternatives:
            if rule.ask and choose:
                options = list(filter(eligible, rule.alternatives))
                selected = choose(task, options) if len(options) > 1 else options[0]
                if selected is None:
                    return False
            else:
                selected = next(filter(eligible, rule.alternatives))
            if not visit(selected, depth + 1):
                return False
        active.remove(task)
        steps.append(task)
        return True

    return steps if all(visit(root, 0) for root in roots) else None


def execute(task: Task, ctx: Optional[Context] = None) -> None:
    """Run the first eligible path without prompting."""
    if ctx is None:
        ctx = {}
    eligible, satisfied = _eligibility(ctx)
    if not eligible(task):
        raise ValueError(f"No eligible path for {task.__name__}")
    for step in _plan([task], eligible, satisfied.__contains__) or ():
        step(ctx)


def execute_interactively(
    ctx: Optional[Context] = None, *, state_path: Optional[Path] = None
) -> None:
    """Collect choices before running any step. Resume interrupted decisions."""
    if ctx is None:
        ctx = {}
    eligible, satisfied = _eligibility(ctx)
    dependencies = {
        dep for rule in _rules.values() for dep in rule.required + rule.alternatives
    }
    roots = [task for task in _rules if task not in dependencies and eligible(task)]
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
        section = _rules[parent].section
        if section:
            name = f"{section} / {name}"
        selected = _prompt(f"Choose for {name}", options)
        if selected:
            decisions[key] = _key(selected)
            save(path, decisions)
        return selected

    plan: List[Task] = []
    visible: List[Tuple[Task, int]] = []

    def build(selector: Choose, finished: Callable[[Task], bool]) -> bool:
        visible.clear()
        steps = _plan(roots, eligible, finished, selector, visible)
        if steps is None:
            return False
        plan[:] = steps
        return True

    if sys.stdin.isatty() and sys.stdout.isatty():
        choices: Dict[Task, Tuple[List[Task], int]] = {}

        def skip(ctx: Context) -> None:
            """Leave a completed task out of this run."""

        @lru_cache(maxsize=None)
        def rerun_options(task: Task) -> List[Task]:
            rule = _rules[task]
            if not all(check(ctx) for check in rule.conditions) or not all(
                map(eligible, rule.required)
            ):
                return []
            actions = rule.alternatives[1:] if rule.section else rule.alternatives
            return list(filter(eligible, actions))

        def decision_key(task: Task) -> str:
            # A first install must not count as a request to reinstall.
            return ("rerun:" if task in satisfied else "") + _key(task)

        def remember(task: Task, option: Task) -> None:
            key = decision_key(task)
            if option is skip:
                decisions.pop(key, None)
            else:
                decisions[key] = _key(option)

        def preview(parent: Task, options: List[Task]) -> Task:
            if parent in choices:
                actions, index = choices[parent]
                return actions[index]
            key = decision_key(parent)
            selected = next(
                (task for task in options if _key(task) == decisions.get(key)),
                options[0],
            )
            choices[parent] = (options, options.index(selected))
            remember(parent, selected)
            return selected

        def finished(task: Task) -> bool:
            if task not in satisfied:
                return False
            if _rules[task].ask:
                actions = rerun_options(task)
                if actions:
                    return preview(task, [skip] + actions) is skip
            return True

        targets: List[Union[Task, str]] = []
        groups: Dict[str, List[Task]] = {}

        def review() -> List[Row]:
            choices.clear()
            build(preview, finished)
            targets.clear()
            groups.clear()
            rows: List[Row] = []
            children: Dict[str, List[Union[Task, str]]] = {"": []}
            items: Dict[Union[Task, str], Row] = {}
            inline: Set[Task] = set()
            # Siblings inherit their parent's section and visible indentation.
            layout = {0: ("", 0)}
            for task, depth in visible:
                section, indent = layout[depth]
                rule = _rules.get(task, _Rule())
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
                    grouped = grouped or options[0] is rule.alternatives[0]
                if rule.section and grouped:
                    section = ""
                    for part in rule.section.split("/"):
                        name = f"{section}/{part}" if section else part
                        if name not in groups:
                            groups[name] = []
                            children[section].append(name)
                            children[name] = []
                            items[name] = Row(part, header=True)
                        if row.options and (task not in satisfied or row.selected):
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
                    remember(member, options[selected])
            else:
                options, _ = choices[target]
                remember(target, options[selection])
            save(path, decisions)

        if not curses.wrapper(pick, review, change, partial(save, path, decisions)):
            return
        save(path, decisions)
    elif not build(choose, satisfied.__contains__):
        return

    elif state_path is not None and reused:
        try:
            if input("Run with saved choices? [y/N] ").strip().lower() not in {
                "y",
                "yes",
            }:
                return
        except EOFError:
            return

    for step in plan:
        step(ctx)
    if state_path is None:
        with suppress(FileNotFoundError):
            path.unlink()
