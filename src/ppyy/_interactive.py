"""Review, persist and execute a session through curses or numbered prompts."""

import curses
import os
import sys
from contextlib import suppress
from pathlib import Path
from typing import Callable, Dict, Iterator, List, Optional, Set, Tuple, Union

from . import packages
from ._decisions import decision_path, load, save
from ._picker import Row, pick
from ._resolver import Choose, _eligibility, _picker_setups, _plan, _run_plan
from ._setup import _SKIP, Task, _Action, _key, _name, _Row, _Setup


def _prompt(label: str, options: List[Task]) -> Optional[Task]:
    choices = {str(i): task for i, task in enumerate(options, 1)}
    for number, task in choices.items():
        print(f"{number}. {_name(task)}")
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


class _InteractiveSession:
    def __init__(
        self,
        path: Path,
        setups: Dict[Task, _Setup],
        roots: List[Task],
        eligible: Callable[[Task], bool],
        satisfied: Set[Task],
    ) -> None:
        self.path = path
        self.setups = setups
        self.roots = roots
        self.eligible = eligible
        self.satisfied = satisfied
        self.reused = False
        self.decisions = load(path)
        self.interactive = sys.stdin.isatty() and sys.stdout.isatty()
        self.active: List[Task] = []
        self.graph: Dict[Task, List[Task]] = {}
        self.missing: Optional[Tuple[Task, str]] = None
        self.choices: Dict[Task, Tuple[List[Task], int]] = {}
        self.targets: List[Union[Task, str]] = []
        self.groups: Dict[str, List[Task]] = {}

    def choose(self, parent: Task, options: List[Task]) -> Optional[Task]:
        key = _key(parent)
        for option in options:
            if self.decisions.get(key) == _key(option):
                self.reused = True
                print(f"Resuming {_name(parent)} with {_name(option)}")
                return option
        name = _name(parent)
        section = self.setups[parent].section
        if section:
            name = f"{section} / {name}"
        selected = _prompt(f"Choose for {name}", options)
        if selected:
            self.decisions[key] = _key(selected)
            save(self.path, self.decisions)
        return selected

    def build(self, selector: Choose) -> bool:
        self.graph.clear()
        self.missing = None
        skipped: Set[Task] = set()
        selections: Dict[Task, Task] = {}
        for task in self.roots:
            spec = self.setups[task]
            if spec.optional and task not in self.satisfied:
                options = list(filter(self.eligible, spec.need_first))
                choice = selector(task, [_SKIP] + options)
                if choice is None:
                    return False
                if choice is _SKIP:
                    skipped.add(task)
                else:
                    selections[task] = choice

        def resolve(task: Task, options: List[Task]) -> Optional[Task]:
            return selections.get(task) or selector(task, options)

        self.active[:] = [task for task in self.roots if task not in skipped]
        # Stop traversal at skipped rows. Their incoming edges still identify
        # missing requirements, without choosing a method or its dependencies.
        if not _plan(
            self.active,
            self.eligible,
            self.satisfied | skipped,
            self.graph,
            self.setups,
            resolve,
        ):
            return False
        for parent, children in self.graph.items():
            for child in children:
                if child in skipped:
                    name = (
                        parent.parent if isinstance(parent, _Action) else _name(parent)
                    )
                    self.missing = (child, f"Error: {name} requires {_name(child)}")
                    return True
        return True

    def preview(self, parent: Task, options: List[Task]) -> Task:
        key = _key(parent)
        selected = next(
            (task for task in options if _key(task) == self.decisions.get(key)),
            options[0],
        )
        self.choices[parent] = (options, options.index(selected))
        self.decisions[key] = _key(selected)
        return selected

    def visible(self) -> Iterator[Tuple[Task, int]]:
        # Show optional prerequisites once, in their own sections.
        seen: Set[Task] = set()

        def walk(task: Task, depth: int) -> Iterator[Tuple[Task, int]]:
            seen.add(task)
            if isinstance(task, _Row) and not self.setups[task].optional:
                return
            yield task, depth
            for child in self.graph.get(task, ()):
                if child not in seen and not self.setups.get(child, _Setup()).optional:
                    yield from walk(child, depth + 1)

        for root in self.roots:
            yield from walk(root, 0)

    def review(self) -> List[Row]:
        self.choices.clear()
        self.build(self.preview)
        self.targets.clear()
        self.groups.clear()
        rows: List[Row] = []
        children: Dict[str, List[Union[Task, str]]] = {"": []}
        items: Dict[Union[Task, str], Row] = {}
        inline: Set[Task] = set()
        # Siblings inherit their parent's section and visible indentation.
        layout = {0: ("", 0)}
        for task, depth in self.visible():
            spec = self.setups.get(task, _Setup())
            section, indent = layout[depth]
            if task in inline and task not in self.choices:
                layout[depth + 1] = (section, indent)
                continue
            row = Row("  " * indent + _name(task))
            if self.missing and task is self.missing[0]:
                row.error = self.missing[1]
            if spec.done_when:
                row.status = "✓" if task in self.satisfied else ""
            grouped = task in self.satisfied
            if task in self.choices:
                options, row.selected = self.choices[task]
                row.options = tuple(_name(option) for option in options)
                inline.add(options[row.selected])
                grouped = grouped or spec.optional or options[0] is spec.need_first[0]
            if spec.section and grouped:
                section = ""
                for part in spec.section.split("/"):
                    name = f"{section}/{part}" if section else part
                    if name not in self.groups:
                        self.groups[name] = []
                        children[section].append(name)
                        children[name] = []
                        items[name] = Row(part, header=True)
                    if row.options:
                        self.groups[name].append(task)
                    section = name
            layout[depth + 1] = (section, indent + 1)
            children[section].append(task)
            items[task] = row

        for name, members in self.groups.items():
            if not members:
                continue
            states = {self.choices[task][1] != 0 for task in members}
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
                self.targets.append(target)
                if isinstance(target, str):
                    render(target, indent + "  ")

        render("", "")
        return rows

    def change(self, index: int, selection: int) -> None:
        target = self.targets[index]
        if isinstance(target, str):
            for member in self.groups[target]:
                options, current = self.choices[member]
                selected = max(1, current) if selection else 0
                self.decisions[_key(member)] = _key(options[selected])
        else:
            options, _ = self.choices[target]
            self.decisions[_key(target)] = _key(options[selection])

    def save(self) -> None:
        save(self.path, self.decisions)

    def _consumed(self, key: str) -> None:
        self.decisions[key] = "skip"
        self.save()

    def reconsider(self, action: _Action, options: List[Task]) -> Optional[Task]:
        print(f"Plan changed: {action.parent} → {action.name} is no longer available.")
        selected = _prompt("Choose a new action", [_SKIP] + options)
        if selected is not None:
            self.decisions[action.parent] = _key(selected)
            self.save()
        return selected

    def execute(self, persistent: bool) -> None:
        if self.interactive:
            # Limit the wait for bytes after Esc before curses initializes.
            use_default = "ESCDELAY" not in os.environ
            if use_default:
                os.environ["ESCDELAY"] = "50"
            try:
                confirmed = curses.wrapper(pick, self.review, self.change, self.save)
            finally:
                if use_default:
                    del os.environ["ESCDELAY"]
            if not confirmed:
                return
            self.save()
        else:
            while self.build(self.choose):
                if not self.missing:
                    break
                task, message = self.missing
                print(message)
                # Ask again without changing the saved plan on cancellation.
                del self.decisions[_key(task)]
            else:
                return
            if persistent and self.reused:
                try:
                    if input("Run with saved choices? [y/N] ").strip().lower() not in {
                        "y",
                        "yes",
                    }:
                        return
                except EOFError:
                    return

        if not _run_plan(
            self.active, self.graph, self.setups, self._consumed, self.reconsider
        ):
            return
        if not persistent:
            with suppress(FileNotFoundError):
                self.path.unlink()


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
        if (
            setups[task].optional
            or (task not in dependencies and not isinstance(task, _Row))
        )
        and eligible(task)
    ]
    if not roots:
        print("No eligible tasks.")
        return

    path = decision_path() if state_path is None else state_path
    session = _InteractiveSession(path, setups, roots, eligible, satisfied)
    session.execute(state_path is not None)
