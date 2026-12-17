"""Single-screen review of the current dependency plan."""

import curses
from bisect import bisect_left, bisect_right
from dataclasses import dataclass
from typing import Callable, Dict, List, Tuple


@dataclass
class Row:
    label: str
    options: Tuple[str, ...] = ()
    selected: int = 0
    header: bool = False
    status: str = "?"


def _draw(
    screen: "curses.window", rows: List[Row], cursor: int, top: int, saved: bool
) -> Tuple[int, int, List[int]]:
    height, width = screen.getmaxyx()
    screen.erase()
    count = max(1, height - 1)
    # Scroll by screen line so section gaps never become cursor targets.
    positions = []
    gaps = 0
    for i, row in enumerate(rows):
        if row.header and i and not row.label.startswith(" "):
            gaps += 1
        positions.append(i + gaps)
    current = positions[cursor]
    top = max(0, current - count + 1, min(top, current, len(rows) + gaps - count))
    status_column = min(max(len(row.label) + 4 for row in rows), width // 2)
    show_status = width >= 30
    highlight_width = status_column + 1 if show_status else status_column
    column = status_column + 6 if show_status else status_column
    # Reserve both brackets even on unselected options. Trailing options
    # have no following column to push right.
    widths: Dict[int, int] = {}
    for row in rows:
        for i, name in enumerate(row.options[:-1]):
            widths[i] = max(widths.get(i, 0), len(name) + 2)

    for position, row in zip(positions, rows):
        y = position - top
        if not 0 <= y < count:
            continue
        active = position == current
        style = curses.A_BOLD if row.header else curses.A_NORMAL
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
        if active and highlight_width:
            screen.chgat(y, 0, highlight_width, style | curses.A_REVERSE)
    if height > 1:
        hints = (
            "Enter Run   s Save   q/Esc Quit   ↑↓ Move   ←→ Choose   PgUp/PgDn Scroll"
        )
        if saved:
            hints = "Saved   " + hints
        screen.addstr(height - 1, 0, hints[: width - 1], curses.A_BOLD)
    screen.refresh()
    return top, count, positions


def pick(
    screen: "curses.window",
    review: Callable[[], List[Row]],
    change: Callable[[int, int], None],
    save: Callable[[], None],
) -> bool:
    rows = review()
    if not rows:
        return False
    cursor = next((i for i, row in enumerate(rows) if row.options), 0)
    top = 0
    saved = False
    while True:
        top, page, positions = _draw(screen, rows, cursor, top, saved)
        key = screen.getch()
        if key in (10, 13, curses.KEY_ENTER):
            return True
        if key in (ord("q"), 27):
            return False
        saved = key == ord("s")
        if saved:
            save()
        elif key == curses.KEY_DOWN:
            cursor = min(cursor + 1, len(rows) - 1)
        elif key == curses.KEY_UP:
            cursor = max(cursor - 1, 0)
        elif key == curses.KEY_NPAGE:
            top += page
            cursor = min(
                bisect_left(positions, positions[cursor] + page), len(rows) - 1
            )
        elif key == curses.KEY_PPAGE:
            top -= page
            cursor = max(bisect_right(positions, positions[cursor] - page) - 1, 0)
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
                save()
