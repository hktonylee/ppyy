"""Single-screen review of the current dependency plan."""

import curses
import sys
import unicodedata
from bisect import bisect_left, bisect_right
from contextlib import suppress
from dataclasses import dataclass
from operator import itemgetter
from typing import Callable, Dict, List, Optional, Set, Tuple


@dataclass
class Row:
    label: str
    options: Tuple[str, ...] = ()
    selected: int = 0
    header: bool = False
    status: str = "?"
    error: str = ""


@dataclass(frozen=True)
class _Colors:
    match: int = curses.A_UNDERLINE
    enabled: int = 0
    unknown: int = 0
    selected: int = curses.A_REVERSE
    selected_match: int = 0


def _colors() -> _Colors:
    try:
        _, background = curses.pair_content(0)
        for pair, foreground in enumerate(
            (curses.COLOR_CYAN, curses.COLOR_GREEN, curses.COLOR_YELLOW), 1
        ):
            curses.init_pair(pair, foreground, background)
        pairs = [curses.color_pair(i) for i in range(1, 4)]
        if getattr(curses, "COLORS", 0) >= 256:
            gray = 238  # #444444 in the xterm palette
            curses.init_pair(4, curses.COLOR_WHITE, gray)
            curses.init_pair(5, curses.COLOR_CYAN, gray)
            pairs.extend((curses.color_pair(4), curses.color_pair(5)))
        return _Colors(*pairs)
    except (curses.error, ValueError):
        return _Colors()


def _style_descriptions(screen: "curses.window", y: int, hints: str, x: int = 0) -> None:
    for hint in hints.split("  "):
        key, _, description = hint.partition(" ")
        if description:
            screen.chgat(y, x + len(key) + 1, len(description), curses.A_NORMAL)
        x += len(hint) + 2


def _draw(
    screen: "curses.window",
    rows: List[Row],
    cursor: int,
    top: int,
    saved: bool,
    prompt: str = "",
    *,
    query: Optional[str] = None,
    center: bool = False,
    highlights: Optional[Dict[int, Set[int]]] = None,
    colors: _Colors,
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
    column = status_column + 6 if show_status else status_column
    # Reserve both brackets even on unselected options. Trailing options
    # have no following column to push right.
    widths: Dict[int, int] = {}
    for row in rows:
        for i, name in enumerate(row.options[:-1]):
            widths[i] = max(widths.get(i, 0), len(name) + 2)

    for i, (position, row) in enumerate(zip(positions, rows)):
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
        if active and status_column:
            style |= colors.selected
            screen.chgat(y, 0, status_column, style)
        if show_status and not row.header and row.status:
            color = colors.enabled if row.status == "✓" else colors.unknown
            if color:
                screen.chgat(y, status_column, 1, color)
        if row.options and colors.enabled:
            selected = row.options[row.selected]
            start = column + choices.index(f"[{selected}]")
            if start < width - 1:
                color = colors.unknown if selected in ("skip", "off", "mixed") else colors.enabled
                screen.chgat(y, start, min(len(selected) + 2, width - 1 - start), color)
        if highlights:
            for offset in highlights.get(i, ()):
                x = len(prefix) + offset
                if x < min(status_column, width - 1):
                    color = colors.selected_match if active and colors.selected_match else colors.match
                    match = (style & ~curses.A_COLOR) | curses.A_BOLD | color
                    screen.chgat(y, x, 1, match)
    if height > 1:
        toggle = "Show" if hide_completed else "Hide"
        hints = (
            f"Enter Run  s Save  q/Esc Quit  . {toggle} done  / Find  ↑↓ Move  ←→ Set"
        )
        if query is not None and width > 1:
            prefix = f"{prompt:<8}  ↓ Next  ↑ Prev  ←→ Set  Tab Jump  Enter/Esc Close  "
            if len(prefix) + 12 >= width:
                prefix = f"{prompt}  Esc Close  "
            if len(prefix) + 8 >= width:
                prefix = ""
            size = width - 1 - len(prefix)
            start = len(query)
            remaining = size
            while start:
                remaining -= 2 if unicodedata.east_asian_width(query[start - 1]) in "WF" else 1
                if remaining < 0:
                    break
                start -= 1
            field = query[start:]
            screen.addstr(height - 1, 0, prefix + field, curses.A_BOLD)
            query_end = screen.getyx()
            menu = prefix[len(prompt) :].lstrip()
            _style_descriptions(screen, height - 1, menu, len(prefix) - len(menu))
            screen.chgat(height - 1, len(prefix), size, curses.A_REVERSE)
            screen.move(*query_end)
        else:
            line = (prompt or hints)[: width - 1]
            screen.addstr(height - 1, 0, line, curses.A_BOLD)
            if not prompt:
                _style_descriptions(screen, height - 1, line)
                screen.move(height - 1, len(line))
    if saved and width > 1:
        cursor_position = screen.getyx()
        y = height // 2
        if height >= 5 and width >= 16:
            x = (width - 15) // 2
            screen.addstr(y - 1, x, " ╭───────────╮ ", curses.A_DIM)
            screen.addstr(y, x,     " │  ✓ Saved  │ ", curses.A_DIM)
            screen.addstr(y + 1, x, " ╰───────────╯ ", curses.A_DIM)
            screen.chgat(y, x + 4, 1, curses.A_BOLD | colors.enabled)
            screen.chgat(y, x + 6, 5, curses.A_BOLD)
        else:
            message = "Saved"[: width - 1]
            x = (width - len(message)) // 2
            screen.addstr(y, x, message, curses.A_BOLD | colors.enabled)
        screen.move(*cursor_position)
    with suppress(curses.error):
        curses.curs_set(int(query is not None and height > 1 and width > 1))
    screen.refresh()
    return top, count, positions


_WHEEL_DOWN = getattr(curses, "BUTTON5_PRESSED", 0)


def _mouse(top: int, page: int, positions: List[int]) -> Tuple[Optional[int], int]:
    """Return the clicked row and signed wheel movement."""
    try:
        _, _, y, _, buttons = curses.getmouse()
    except curses.error:
        # Apple's four-button ncurses emits KEY_MOUSE without data for wheel down.
        return None, int(sys.platform == "darwin" and not _WHEEL_DOWN)
    if buttons & curses.BUTTON4_PRESSED:
        return None, -1
    if buttons & _WHEEL_DOWN:
        return None, 1
    if buttons & curses.BUTTON1_PRESSED and 0 <= y < page:
        line = top + y
        index = bisect_left(positions, line)
        if index < len(positions) and positions[index] == line:
            return index, 0
    return None, 0


def _score(word: str, name: str) -> Tuple[int, List[int]]:
    start = name.find(word)
    if start >= 0:
        score = 4 if name == word else 3 if start == 0 else 2
        return score, list(range(start, start + len(word)))
    positions = []
    start = 0
    for char in word:
        index = name.find(char, start)
        if index < 0:
            return 0, []
        positions.append(index)
        start = index + 1
    return 1, positions


def _matches(rows: List[Row], query: str) -> Tuple[List[int], Dict[int, Set[int]]]:
    words = query.casefold().split()
    sections: List[int] = []
    ranked = []
    highlights: Dict[int, Set[int]] = {}
    scores = []
    for i, row in enumerate(rows):
        name = row.label.lstrip()
        depth = (len(row.label) - len(name)) // 2
        del sections[depth:]
        folded = name.casefold()
        scores.append([(*_score(word, folded), i) for word in words])
        # Each word can match the row itself or any parent section.
        parts = [scores[i], *(scores[parent] for parent in sections)]
        best = [max(candidates, key=itemgetter(0)) for candidates in zip(*parts)]
        if all(score for score, _, _ in best):
            ranked.append((-sum(score for score, _, _ in best), i))
            for _, positions, part in best:
                highlights.setdefault(part, set()).update(positions)
        if row.header:
            sections.append(i)

    # Case folding can expand one displayed character into several letters.
    for part, offsets in highlights.items():
        label = rows[part].label
        columns = [i for i, char in enumerate(label) for _ in char.casefold()]
        indent = len(label) - len(label.lstrip())
        highlights[part] = {columns[indent + offset] for offset in offsets}
    return [i for _, i in sorted(ranked)], highlights


def _search(
    screen: "curses.window",
    rows: List[Row],
    cursor: int,
    top: int,
    update: Callable[[int, int], int],
    colors: _Colors,
) -> Tuple[int, int]:
    origin = cursor
    query = ""
    matches = [cursor]
    highlights: Dict[int, Set[int]] = {}
    index = 0
    while True:
        status = f"{index + 1}/{len(matches)}" if matches else "No match"
        top, page, positions = _draw(
            screen,
            rows,
            cursor,
            top,
            False,
            status if query.strip() else "Search",
            query=query,
            center=bool(query.strip() and matches),
            highlights=highlights,
            colors=colors,
        )
        key = screen.get_wch()
        if key == curses.KEY_MOUSE:
            clicked, scroll = _mouse(top, page, positions)
            if clicked is not None:
                return clicked, top
            if not scroll:
                continue
            key = curses.KEY_DOWN if scroll > 0 else curses.KEY_UP
        if key in ("\x1b", "\n", "\r", curses.KEY_ENTER) or (key == "\t" and matches):
            return cursor, top
        if key in (curses.KEY_UP, curses.KEY_DOWN) and matches:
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
        matches, highlights = _matches(rows, query) if query.strip() else ([origin], {})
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
    colors = _colors()
    with suppress(curses.error):
        curses.mousemask(curses.BUTTON1_PRESSED | curses.BUTTON4_PRESSED | _WHEEL_DOWN)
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
            screen, rows, cursor, top, saved, error, colors=colors, hide_completed=hide_completed
        )
        if saved:
            screen.timeout(900)
        key = screen.getch()
        if saved:
            screen.timeout(-1)
            saved = False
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
        if key == ord("s"):
            save()
            saved = True
        elif key == curses.KEY_MOUSE:
            clicked, scroll = _mouse(top, page, positions)
            if clicked is not None:
                cursor = clicked
            elif 0 <= cursor + scroll < len(rows):
                top += positions[cursor + scroll] - positions[cursor]
                cursor += scroll
        elif key == ord("/"):
            cursor, top = _search(screen, rows, cursor, top, update, colors)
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
