"""Layout and curses rendering for the dependency picker."""

import curses
import unicodedata
from contextlib import suppress
from dataclasses import dataclass
from typing import Dict, List, Optional, Set, Tuple

_MIN_STATUS_WIDTH = 30
_SELECTED_BACKGROUND = 238  # #444444 in the xterm palette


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
            curses.init_pair(4, curses.COLOR_WHITE, _SELECTED_BACKGROUND)
            curses.init_pair(5, curses.COLOR_CYAN, _SELECTED_BACKGROUND)
            pairs.extend((curses.color_pair(4), curses.color_pair(5)))
        return _Colors(*pairs)
    except (curses.error, ValueError):
        return _Colors()


@dataclass(frozen=True)
class _Layout:
    top: int
    page: int
    positions: List[int]
    width: int
    status_column: int
    action_column: int
    option_widths: Dict[int, int]


def _layout(
    rows: List[Row], cursor: int, top: int, height: int, width: int, center: bool
) -> _Layout:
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
    show_status = width >= _MIN_STATUS_WIDTH
    column = status_column + 6 if show_status else status_column
    # Reserve both brackets even on unselected options. Trailing options
    # have no following column to push right.
    widths: Dict[int, int] = {}
    for row in rows:
        for i, name in enumerate(row.options[:-1]):
            widths[i] = max(widths.get(i, 0), len(name) + 2)
    return _Layout(top, count, positions, width, status_column, column, widths)


def _choices(row: Row, layout: _Layout) -> str:
    names = [
        (f"[{name}]" if i == row.selected else f" {name} ").ljust(
            layout.option_widths.get(i, 0)
        )
        for i, name in enumerate(row.options)
    ]
    choices = " ".join(names).rstrip()
    if len(choices) > layout.width - layout.action_column - 1:
        choices = f"< [{row.options[row.selected]}] >"
    return choices


def _draw_rows(
    screen: "curses.window",
    rows: List[Row],
    cursor: int,
    layout: _Layout,
    colors: _Colors,
    highlights: Optional[Dict[int, Set[int]]],
) -> None:
    width = layout.width
    column = layout.action_column
    status_column = layout.status_column
    show_status = width >= _MIN_STATUS_WIDTH
    for i, (position, row) in enumerate(zip(layout.positions, rows)):
        y = position - layout.top
        if not 0 <= y < layout.page:
            continue
        active = i == cursor
        style = curses.A_BOLD if row.header else curses.A_NORMAL
        prefix = "> " if active else "  "
        line = prefix + row.label
        if show_status and not row.header:
            line = line[:status_column].ljust(status_column) + row.status
        if row.options:
            choices = _choices(row, layout)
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
                color = (
                    colors.unknown
                    if selected in ("skip", "off", "mixed")
                    else colors.enabled
                )
                screen.chgat(y, start, min(len(selected) + 2, width - 1 - start), color)
        if highlights:
            for offset in highlights.get(i, ()):
                x = len(prefix) + offset
                if x < min(status_column, width - 1):
                    color = (
                        colors.selected_match
                        if active and colors.selected_match
                        else colors.match
                    )
                    match = (style & ~curses.A_COLOR) | curses.A_BOLD | color
                    screen.chgat(y, x, 1, match)


def _style_descriptions(
    screen: "curses.window", y: int, hints: str, x: int = 0
) -> None:
    for hint in hints.split("  "):
        key, _, description = hint.partition(" ")
        if description:
            screen.chgat(y, x + len(key) + 1, len(description), curses.A_NORMAL)
        x += len(hint) + 2


def _draw_search(
    screen: "curses.window", y: int, width: int, prompt: str, query: str
) -> None:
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
    screen.addstr(y, 0, prefix + field, curses.A_BOLD)
    query_end = screen.getyx()
    menu = prefix[len(prompt) :].lstrip()
    _style_descriptions(screen, y, menu, len(prefix) - len(menu))
    screen.chgat(y, len(prefix), size, curses.A_REVERSE)
    screen.move(*query_end)


def _draw_footer(
    screen: "curses.window",
    y: int,
    width: int,
    prompt: str,
    query: Optional[str],
    hide_completed: bool,
) -> None:
    if query is not None and width > 1:
        _draw_search(screen, y, width, prompt, query)
        return
    toggle = "Show" if hide_completed else "Hide"
    hints = f"Enter Run  s Save  q/Esc Quit  . {toggle} done  / Find  ↑↓ Move  ←→ Set"
    line = (prompt or hints)[: width - 1]
    screen.addstr(y, 0, line, curses.A_BOLD)
    if not prompt:
        _style_descriptions(screen, y, line)
        screen.move(y, len(line))


def _draw_saved(
    screen: "curses.window", height: int, width: int, colors: _Colors
) -> None:
    cursor_position = screen.getyx()
    y = height // 2
    if height >= 5 and width >= 16:
        x = (width - 15) // 2
        screen.addstr(y - 1, x, " ╭───────────╮ ", curses.A_DIM)
        screen.addstr(y, x, " │  ✓ Saved  │ ", curses.A_DIM)
        screen.addstr(y + 1, x, " ╰───────────╯ ", curses.A_DIM)
        screen.chgat(y, x + 4, 1, curses.A_BOLD | colors.enabled)
        screen.chgat(y, x + 6, 5, curses.A_BOLD)
    else:
        message = "Saved"[: width - 1]
        x = (width - len(message)) // 2
        screen.addstr(y, x, message, curses.A_BOLD | colors.enabled)
    screen.move(*cursor_position)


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
) -> _Layout:
    height, width = screen.getmaxyx()
    layout = _layout(rows, cursor, top, height, width, center)
    screen.erase()
    _draw_rows(screen, rows, cursor, layout, colors, highlights)
    if height > 1:
        _draw_footer(screen, height - 1, width, prompt, query, hide_completed)
    if saved and width > 1:
        _draw_saved(screen, height, width, colors)
    with suppress(curses.error):
        curses.curs_set(int(query is not None and height > 1 and width > 1))
    screen.refresh()
    return layout
