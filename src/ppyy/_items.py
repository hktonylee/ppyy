"""Register optional actions for the interactive picker."""

from pathlib import Path
from typing import Callable, Mapping, Optional, Sequence, Union

import ppyy

Action = Callable[[], object]


def _name(task: "ppyy.Task", name: str, key: str) -> None:
    # Preserve decision keys from scripts that defined these tasks inline.
    task.__module__ = "__main__"
    task.__qualname__ = key
    task.__name__ = name


def name_row(task: "ppyy.Task", section: str, label: str) -> None:
    _name(
        task,
        label if len(label) <= 34 else Path(label).name,
        f"{section} / {label}",
    )


def skip() -> None:
    """Leave an optional action out of this run."""


_name(skip, "skip", "skip")


def action_row(key: str, label: str) -> "ppyy.Task":
    def row() -> None:
        pass

    _name(row, label, key)
    return row


def action_task(key: str, name: str, action: Action) -> "ppyy.Task":
    def perform() -> None:
        print(f"{key} → {name}", flush=True)
        action()

    _name(perform, name, name)
    return perform


def item(
    label: str,
    *,
    section: Optional[str] = None,
    done: Optional[Union[bool, "ppyy.Predicate"]] = None,
    need: Sequence[Optional["ppyy.Task"]] = (),
    action_needs: Optional[Mapping[str, "ppyy.Task"]] = None,
    **actions: Action,
) -> Optional["ppyy.Task"]:
    """Register zero-argument actions in preference order, with skip first."""
    if not actions:
        return None
    section = ppyy._section_path(section)
    options = []
    for name, action in actions.items():
        option = action_task(f"{section} / {label}", name, action)
        if action_needs and name in action_needs:
            # Manager prerequisites belong to the action, not a separate picker row.
            ppyy._setups[option] = ppyy._Setup(need=(action_needs[name],))
        options.append(option)

    return ppyy.setup(
        label,
        section=section,
        need=need,
        need_first=options,
        done_when=done if callable(done) or done is None else lambda: bool(done),
    )(action_row(f"{section} / {label}", label))
