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


def skip(ctx: "ppyy.Context") -> None:
    """Leave an optional action out of this run."""


_name(skip, "skip", "skip")


def alternative(key: str, name: str, action: Action) -> "ppyy.Task":
    return action_task(key, name, lambda ctx: action())


def action_row(key: str, label: str) -> "ppyy.Task":
    def row(ctx: "ppyy.Context") -> None:
        pass

    _name(row, label, key)
    return row


def action_task(
    key: str, name: str, action: Callable[["ppyy.Context"], object]
) -> "ppyy.Task":
    def perform(ctx: "ppyy.Context") -> None:
        print(f"{key} → {name}", flush=True)
        action(ctx)

    _name(perform, name, name)
    return perform


def item(
    section: str,
    label: str,
    *,
    done: Optional[Union[bool, "ppyy.Predicate"]] = None,
    need: Sequence[Optional["ppyy.Task"]] = (),
    action_needs: Optional[Mapping[str, "ppyy.Task"]] = None,
    **actions: Action,
) -> Optional["ppyy.Task"]:
    """Register zero-argument actions in preference order, with skip first."""
    if not actions:
        return None
    options = []
    for name, action in actions.items():
        option = alternative(f"{section} / {label}", name, action)
        if action_needs and name in action_needs:
            ppyy.setup(need=[action_needs[name]])(option)
        options.append(option)

    return ppyy.setup(
        section,
        label,
        need=need,
        need_first=options,
        done_when=done if callable(done) or done is None else lambda ctx: bool(done),
    )(action_row(f"{section} / {label}", label))
