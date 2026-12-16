"""Register optional actions for the interactive picker."""

from pathlib import Path
from typing import Callable, Optional

import ppyy

Action = Callable[[], object]


def _name(task: "ppyy.Task", name: str, key: str) -> None:
    # Preserve decision keys from scripts that defined these tasks inline.
    task.__module__ = "__main__"
    task.__qualname__ = key
    task.__name__ = name


def _alternative(key: str, name: str, action: Action) -> "ppyy.Task":
    def perform(ctx: "ppyy.Context") -> None:
        print(f"{key} → {name}", flush=True)
        action()

    _name(perform, name, f"{key}.{name}")
    return perform


def item(
    section: str,
    label: str,
    *,
    key_prefix: str = "",
    done: Optional[bool] = None,
    **actions: Action,
) -> None:
    """Register zero-argument actions in preference order, with skip first."""
    if not actions:
        return
    key = f"{section} / {label}"
    options = [_alternative(key, name, action) for name, action in actions.items()]

    def skip(ctx: "ppyy.Context") -> None:
        pass

    _name(skip, "skip", "skip")

    @ppyy.need_first(skip, *options, ask=True, section=section)
    def row(ctx: "ppyy.Context") -> None:
        pass

    if done is not None:
        ppyy.done_when(lambda ctx: done)(row)
    _name(row, label if len(label) <= 34 else Path(label).name, key_prefix + key)
