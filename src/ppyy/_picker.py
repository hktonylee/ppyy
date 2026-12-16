"""Single-screen review of the current dependency plan."""

import curses
from dataclasses import dataclass
from typing import Callable, Dict, List, Tuple


@dataclass
class Row:
    label: str
    options: Tuple[str, ...] = ()
    selected: int = 0
    header: bool = False
    status: str = "—"


def _draw(screen: "curses.window", rows: List[Row], cursor: int, top: int) -> int:
    height, width = screen.getmaxyx()
    screen.erase()
    count = max(1, height - 1)
    top = max(0, cursor - count + 1, min(top, cursor, len(rows) - count))
    status_column = min(max(len(row.label) + 4 for row in rows), width // 2)
    show_status = width >= 30
    column = status_column + 6 if show_status else status_column
    # Reserve both brackets even on unselected options. Trailing options
    # have no following column to push right.
    widths: Dict[int, int] = {}
    for row in rows:
        for i, name in enumerate(row.options[:-1]):
            widths[i] = max(widths.get(i, 0), len(name) + 2)

    for y, row in enumerate(rows[top : top + count]):
        active = top + y == cursor
        style = curses.A_REVERSE if active else curses.A_NORMAL
        if row.header:
            style |= curses.A_BOLD
        prefix = "> " if active else "  "
        line = prefix + row.label
        if show_status and not row.header:
            line = line[:status_column].ljust(status_column) + row.status
        if row.options:
            names = [
                (f"[{name}]" if i == row.selected else f" {name} ").ljust(
                    widths.get(i, 0)
                )
                for i, name in enumerate(row.options)
            ]
            choices = " ".join(names).rstrip()
            if len(choices) > width - column - 1:
                choices = f"< [{row.options[row.selected]}] >"
            line = line[:column].ljust(column) + choices
        screen.addstr(y, 0, line[: max(0, width - 1)], style)
    if height > 1:
        hints = "Enter Run   q Quit   ↑↓ Move   ←→ Choose"
        if any(row.label.startswith("* ") for row in rows):
            hints += "   * Pick individually"
        screen.addstr(height - 1, 0, hints[: width - 1], curses.A_BOLD)
    screen.refresh()
    return top


def pick(
    screen: "curses.window",
    review: Callable[[], List[Row]],
    change: Callable[[int, int], None],
) -> bool:
    rows = review()
    if not rows:
        return False
    cursor = next((i for i, row in enumerate(rows) if row.options), 0)
    top = 0
    while True:
        top = _draw(screen, rows, cursor, top)
        key = screen.getch()
        if key in (10, 13, curses.KEY_ENTER):
            return True
        if key == ord("q"):
            return False
        if key == curses.KEY_DOWN:
            cursor = min(cursor + 1, len(rows) - 1)
        elif key == curses.KEY_UP:
            cursor = max(cursor - 1, 0)
        elif key in (curses.KEY_LEFT, curses.KEY_RIGHT):
            row = rows[cursor]
            if row.options:
                delta = 1 if key == curses.KEY_RIGHT else -1
                selection = (
                    int(delta > 0)
                    if row.header
                    else (row.selected + delta) % len(row.options)
                )
                change(cursor, selection)
                rows = review()
