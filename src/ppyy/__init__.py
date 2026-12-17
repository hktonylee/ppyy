"""Pick Paths, Yield Your Way."""

import curses
import os
import subprocess
import sys
from contextlib import suppress
from dataclasses import dataclass, field, replace
from functools import lru_cache, partial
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
)

from . import _items, packages, platform
from ._decisions import decision_path, load, save
from ._items import item
from ._picker import Row, pick
from .packages import package, package_manager

__all__ = [
    "command",
    "execute",
    "execute_interactively",
    "files",
    "item",
    "package",
    "package_manager",
    "platform",
    "predicate",
    "run",
    "run_powershell",
    "run_shell",
    "setup",
    "setup_section",
]

Predicate = Callable[[], bool]
Task = Callable[[], None]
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


def _shell_path() -> Optional[List[str]]:
    # Include interactive startup files. Delimit PATH separately from shell output.
    try:
        result = run(
            os.environ.get("SHELL") or "/bin/sh",
            "-lic",
            r"""printf '\000%s\000' "$PATH" """,
            stdin=subprocess.DEVNULL,
            capture_output=True,
            timeout=10,
        )
    except (OSError, subprocess.SubprocessError):
        return None
    parts = os.fsdecode(result.stdout).split("\0")
    if len(parts) < 3:
        return None
    return [
        path
        for path in parts[-2].split(os.pathsep)
        if os.path.isabs(path) and os.path.isdir(path)
    ]


def _merge_path(before: List[str], after: List[str]) -> None:
    # Keep process-specific entries and insert new directories in shell order.
    paths = os.get_exec_path()
    index = 0
    for path in dict.fromkeys(after):
        if path in paths:
            index = paths.index(path) + 1
        elif path not in before:
            paths.insert(index, path)
            index += 1
    if paths != os.get_exec_path():
        os.environ["PATH"] = os.pathsep.join(paths)


def run_shell(
    script: Union[str, bytes],
    *args: _Arg,
    shell: str = "sh",
    export_path: bool = False,
    **kwargs: Any,
) -> "subprocess.CompletedProcess[Any]":
    """Run a script and optionally import new login-shell PATH directories."""
    before = _shell_path() if export_path else None
    # For sh -c, reserve $0 so the first installer argument becomes $1.
    result = run(shell, "-c", script, "--", *args, **kwargs)
    if before is not None:
        after = _shell_path()
        if after is not None:
            _merge_path(before, after)
    return result


def run_powershell(script: str, **kwargs: Any) -> "subprocess.CompletedProcess[Any]":
    """Run a Windows PowerShell script without profiles or prompts."""
    return run(
        "powershell.exe", "-NoProfile", "-NonInteractive", "-Command", script, **kwargs
    )


def command(*args: _Arg) -> Callable[[], "subprocess.CompletedProcess[Any]"]:
    """Return a zero-argument callable that runs the command when invoked."""
    return partial(run, *args)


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
    manager: Optional[str] = None

    def completed_if_enabled(self) -> bool:
        return all(check() for check in self.conditions) and any(
            done() for done in self.done_when
        )


_setups: Dict[Task, _Setup] = {}


def predicate(check: Predicate) -> Predicate:
    """Mark a boolean check without registering it as a task."""
    return check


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
    """Register a section immediately and expose the values its function returns."""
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
    done_when: Optional[Predicate] = None,
    enabled: Optional[Predicate] = None,
    disabled: Optional[Predicate] = None,
    enabled_any: Sequence[Predicate] = (),
    enabled_all: Sequence[Predicate] = (),
    disabled_any: Sequence[Predicate] = (),
    disabled_all: Sequence[Predicate] = (),
) -> Callable[[Task], Task]:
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

    def register(fn: Task) -> Task:
        spec = _setups.setdefault(fn, _Setup())
        spec.conditions.extend(conditions)
        spec.need += required
        if done_when is not None:
            spec.done_when.append(done_when)
        if section or need_first:
            if spec.need_first:
                raise ValueError(f"{fn.__name__} already has a need_first rule")
            spec.section = section
            spec.need_first = tuple(need_first or ())
            spec.ask = ask
            if section and (label or not need_first):
                name = label or fn.__name__
                spec.label = name
                _items.name_row(fn, section, name)
                spec.optional = spec.ask = True
                if not need_first:
                    spec.action = action or "run"
                    spec.need_first = (
                        _items.action_task(
                            f"{section} / {name}", spec.action, lambda: None
                        ),
                    )
        return fn

    return register


def _eligibility(
    setups: Optional[Dict[Task, _Setup]] = None,
) -> Tuple[Callable[[Task], bool], Set[Task]]:
    if setups is None:
        setups = packages._resolve(_setups)
    satisfied: Set[Task] = set()
    visiting: Set[Task] = set()

    @lru_cache(maxsize=None)
    def eligible(task: Task) -> bool:
        if task in visiting:
            raise ValueError(f"Dependency cycle at {task.__name__}")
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
    setups: Dict[Task, _Setup],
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
        if not any(check() for check in checks):
            task()

    for root in roots:
        visit(root)


def execute(task: Task) -> None:
    """Run the first eligible path without prompting."""
    setups = packages._resolve(_setups)
    eligible, satisfied = _eligibility(setups)
    if not eligible(task):
        raise ValueError(f"No eligible path for {task.__name__}")
    graph: Dict[Task, List[Task]] = {}
    _plan([task], eligible, satisfied, graph, setups)
    _run_plan([task], graph, setups)


def _picker_setups() -> Dict[Task, _Setup]:
    """Combine declarations for display without changing direct calls or execute()."""
    rows: Dict[str, List[Task]] = {}
    for task, spec in _setups.items():
        if spec.optional:
            rows.setdefault(_key(task), []).append(task)

    aliases: Dict[Task, Task] = {}
    grouped: Dict[Task, _Setup] = {}
    for key, tasks in rows.items():
        if len(tasks) == 1:
            continue
        row = _items.action_row(key, tasks[0].__name__)
        first = _setups[tasks[0]]
        group = _Setup(
            section=first.section, label=first.label, optional=True, ask=True
        )
        grouped[row] = group
        for task in tasks:
            spec = _setups[task]
            name = spec.action
            if not name:
                raise ValueError(f"Cannot combine need_first with other rows for {key}")
            if any(option.__name__ == name for option in group.need_first):
                raise ValueError(f"Duplicate action {name} for {key}")
            aliases[task] = row
            option = _items.action_task(key, name, task)
            group.need_first += (option,)
            grouped[option] = _Setup(
                conditions=spec.conditions,
                need=spec.need,
                done_when=group.done_when,
            )
            if spec.done_when:
                group.done_when.append(spec.completed_if_enabled)

    if not aliases:
        return _setups

    def remap(tasks: Tuple[Task, ...]) -> Tuple[Task, ...]:
        return tuple(aliases.get(task, task) for task in tasks)

    # Replacing a key preserves the first declaration's position.
    result = {aliases.get(task, task): spec for task, spec in _setups.items()}
    result.update(grouped)
    return {
        task: replace(spec, need=remap(spec.need), need_first=remap(spec.need_first))
        for task, spec in result.items()
    }


def execute_interactively(*, state_path: Optional[Path] = None) -> None:
    """Collect choices before running any step. Resume interrupted decisions."""
    setups = packages._resolve(_picker_setups())
    eligible, satisfied = _eligibility(setups)
    dependencies = {
        dep for spec in setups.values() for dep in spec.need + spec.need_first
    }
    roots = [
        task
        for task in setups
        if (setups[task].optional or task not in dependencies) and eligible(task)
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
        section = setups[parent].section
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
            spec = setups[task]
            if spec.optional and task not in satisfied:
                options = list(filter(eligible, spec.need_first))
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
        steps = _plan(active, eligible, satisfied, graph, setups, resolve)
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
                    if child not in seen and not setups.get(child, _Setup()).optional:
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
                spec = setups.get(task, _Setup())
                section, indent = layout[depth]
                if task in inline and task not in choices:
                    layout[depth + 1] = (section, indent)
                    continue
                row = Row("  " * indent + task.__name__)
                if spec.done_when:
                    row.status = "✓" if task in satisfied else ""
                grouped = task in satisfied
                if task in choices:
                    options, row.selected = choices[task]
                    row.options = tuple(option.__name__ for option in options)
                    inline.add(options[row.selected])
                    grouped = (
                        grouped or spec.optional or options[0] is spec.need_first[0]
                    )
                if spec.section and grouped:
                    section = ""
                    for part in spec.section.split("/"):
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
                        if setups.get(task, _Setup()).optional:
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

    _run_plan(active, graph, setups)
    if state_path is None:
        with suppress(FileNotFoundError):
            path.unlink()


# File helpers import the task decorators and command helpers defined above.
from . import files
