"""Single-screen review of the current dependency plan."""

import curses
from bisect import bisect_left, bisect_right
from contextlib import suppress
from dataclasses import dataclass
from typing import Callable, Dict, List, Optional, Tuple


@dataclass
class Row:
    label: str
    options: Tuple[str, ...] = ()
    selected: int = 0
    header: bool = False
    status: str = "?"
    error: str = ""


def _draw(
    screen: "curses.window",
    rows: List[Row],
    cursor: int,
    top: int,
    saved: bool,
    prompt: str = "",
    *,
    center: bool = False,
    hide_completed: bool = False,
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
    if center:
        top = current - count // 2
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
        toggle = "Show" if hide_completed else "Hide"
        hints = (
            f"Enter Run  s Save  q/Esc Quit  . {toggle} done  / Find  ↑↓ Move  ←→ Set  PgUp/PgDn"
        )
        if saved:
            hints = "Saved   " + hints
        screen.addstr(height - 1, 0, (prompt or hints)[: width - 1], curses.A_BOLD)
    screen.refresh()
    return top, count, positions


def _clicked_row(top: int, page: int, positions: List[int]) -> Optional[int]:
    try:
        _, _, y, _, buttons = curses.getmouse()
    except curses.error:
        return None
    if not buttons & curses.BUTTON1_PRESSED or not 0 <= y < page:
        return None
    line = top + y
    index = bisect_left(positions, line)
    if index < len(positions) and positions[index] == line:
        return index
    return None


def _score(word: str, name: str) -> int:
    if name == word:
        return 4
    if name.startswith(word):
        return 3
    if word in name:
        return 2
    letters = iter(name)
    return int(all(char in letters for char in word))


def _matches(rows: List[Row], query: str) -> List[int]:
    words = query.casefold().split()
    sections: List[str] = []
    ranked = []
    for i, row in enumerate(rows):
        name = row.label.lstrip()
        depth = (len(row.label) - len(name)) // 2
        del sections[depth:]
        name = name.casefold()
        scores = [
            max(_score(word, part) for part in [name, *sections]) for word in words
        ]
        if all(scores):
            ranked.append((-sum(scores), i))
        if row.header:
            sections.append(name)
    return [i for _, i in sorted(ranked)]


def _search(
    screen: "curses.window",
    rows: List[Row],
    cursor: int,
    top: int,
    update: Callable[[int, int], int],
) -> Tuple[int, int]:
    origin = cursor
    query = ""
    matches = [cursor]
    index = 0
    while True:
        status = f"{index + 1}/{len(matches)}" if matches else "No match"
        prompt = (
            f"/{query}   {status}   Enter/↓ Next   ↑ Prev   ←→ Set   Tab Jump   Esc Close"
            if query.strip()
            else "/   Search names and sections   ←→ Set   Esc Close"
        )
        top, page, positions = _draw(
            screen,
            rows,
            cursor,
            top,
            False,
            prompt,
            center=bool(query.strip() and matches),
        )
        key = screen.get_wch()
        if key == curses.KEY_MOUSE:
            clicked = _clicked_row(top, page, positions)
            if clicked is not None:
                return clicked, top
            continue
        if key == "\x1b" or (key == "\t" and matches):
            return cursor, top
        if (
            key in (curses.KEY_UP, curses.KEY_DOWN, "\n", "\r", curses.KEY_ENTER)
            and matches
        ):
            index = (index + (-1 if key == curses.KEY_UP else 1)) % len(matches)
            cursor = matches[index]
            continue
        previous = query
        if (
            key in (curses.KEY_LEFT, curses.KEY_RIGHT)
            and matches
            and rows[cursor].options
        ):
            cursor = update(cursor, int(key))
            origin = min(origin, len(rows) - 1)
        elif key in ("\b", "\x7f", curses.KEY_BACKSPACE):
            query = query[:-1]
        elif isinstance(key, str) and key.isprintable():
            query += key
        else:
            continue
        matches = _matches(rows, query) if query.strip() else [origin]
        index = matches.index(cursor) if query == previous and cursor in matches else 0
        if matches:
            cursor = matches[index]


def _pending_indices(rows: List[Row]) -> List[int]:
    # Walk backwards so a header survives only if it has a visible child.
    indices = []
    next_indent = 0
    for index in reversed(range(len(rows))):
        row = rows[index]
        indent = len(row.label) - len(row.label.lstrip())
        if row.header:
            if next_indent <= indent:
                continue
        elif row.status == "✓":
            continue
        indices.append(index)
        next_indent = indent
    return indices[::-1]


def pick(
    screen: "curses.window",
    review: Callable[[], List[Row]],
    change: Callable[[int, int], None],
    save: Callable[[], None],
) -> bool:
    plan = review()
    rows = plan.copy()
    if not plan:
        return False
    with suppress(curses.error):
        curses.mousemask(curses.BUTTON1_PRESSED)
    cursor = next((i for i, row in enumerate(plan) if row.options), 0)
    top = 0
    saved = False
    error = ""
    hide_completed = False
    indices = list(range(len(plan)))

    def update(cursor: int, key: int) -> int:
        nonlocal plan, indices, hide_completed
        target = indices[cursor] if indices else 0
        if key == ord("."):
            hide_completed = not hide_completed
        else:
            row = rows[cursor]
            delta = 1 if key == curses.KEY_RIGHT else -1
            selection = (
                int(delta > 0)
                if row.header
                else (row.selected + delta) % len(row.options)
            )
            change(target, selection)
            plan = review()
            save()
        indices = _pending_indices(plan) if hide_completed else list(range(len(plan)))
        # Keep search and normal navigation on the same visible rows.
        rows[:] = [plan[i] for i in indices] or [Row("All tasks completed", status="")]
        return min(bisect_left(indices, target), len(rows) - 1)

    while True:
        top, page, positions = _draw(
            screen, rows, cursor, top, saved, error, hide_completed=hide_completed
        )
        key = screen.getch()
        error = ""
        if key in (10, 13, curses.KEY_ENTER):
            for index, row in enumerate(rows):
                if row.error:
                    cursor, error = index, row.error
                    break
            else:
                return True
            continue
        if key in (ord("q"), 27):
            return False
        saved = key == ord("s")
        if saved:
            save()
        elif key == curses.KEY_MOUSE:
            clicked = _clicked_row(top, page, positions)
            if clicked is not None:
                cursor = clicked
        elif key == ord("/"):
            cursor, top = _search(screen, rows, cursor, top, update)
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
        elif key == ord(".") or (
            key in (curses.KEY_LEFT, curses.KEY_RIGHT) and rows[cursor].options
        ):
            cursor = update(cursor, key)
