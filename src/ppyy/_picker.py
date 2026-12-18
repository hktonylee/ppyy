"""Keyboard and mouse interaction for the dependency picker."""

import curses
import sys
from bisect import bisect_left, bisect_right
from contextlib import suppress
from typing import Callable, Dict, List, Optional, Set, Tuple, Union

from ._picker_search import _matches
from ._picker_view import Row as Row, _colors, _draw, _Layout

_SAVE_DURATION_MS = 900
_WHEEL_DOWN = getattr(curses, "BUTTON5_PRESSED", 0)


def _mouse(layout: _Layout) -> Tuple[Optional[int], int]:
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
    if buttons & curses.BUTTON1_PRESSED and 0 <= y < layout.page:
        line = layout.top + y
        positions = layout.positions
        index = bisect_left(positions, line)
        if index < len(positions) and positions[index] == line:
            return index, 0
    return None, 0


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


class _Picker:
    def __init__(
        self,
        review: Callable[[], List[Row]],
        change: Callable[[int, int], None],
        save: Callable[[], None],
    ) -> None:
        self.review = review
        self.change = change
        self.save = save
        self.plan = review()
        self.rows = self.plan
        self.indices = list(range(len(self.plan)))
        self.cursor = next((i for i, row in enumerate(self.rows) if row.options), 0)
        self.top = 0
        self.hide_completed = False
        self.saved = False
        self.error = ""

    def refresh(self) -> None:
        # Keep the same plan row selected when the visible rows change.
        target = self.indices[self.cursor] if self.indices else 0
        self.indices = (
            _pending_indices(self.plan)
            if self.hide_completed
            else list(range(len(self.plan)))
        )
        self.rows = [self.plan[i] for i in self.indices] or [
            Row("All tasks completed", status="")
        ]
        self.cursor = min(bisect_left(self.indices, target), len(self.rows) - 1)

    def toggle_completed(self) -> None:
        self.hide_completed = not self.hide_completed
        self.refresh()

    def select(self, direction: int) -> None:
        row = self.rows[self.cursor]
        selection = (
            int(direction > 0)
            if row.header
            else (row.selected + direction) % len(row.options)
        )
        self.change(self.indices[self.cursor], selection)
        self.plan = self.review()
        self.save()
        self.refresh()

    def move(self, direction: int) -> None:
        self.cursor = max(0, min(self.cursor + direction, len(self.rows) - 1))

    def page(self, layout: _Layout, direction: int) -> None:
        self.top += direction * layout.page
        line = layout.positions[self.cursor] + direction * layout.page
        if direction > 0:
            self.cursor = min(bisect_left(layout.positions, line), len(self.rows) - 1)
        else:
            self.cursor = max(bisect_right(layout.positions, line) - 1, 0)

    def mouse(self, layout: _Layout) -> None:
        clicked, scroll = _mouse(layout)
        if clicked is not None:
            self.cursor = clicked
        elif 0 <= self.cursor + scroll < len(self.rows):
            positions = layout.positions
            self.top += positions[self.cursor + scroll] - positions[self.cursor]
            self.cursor += scroll

    def handle_search_key(
        self, query: str, key: Union[int, str], has_matches: bool
    ) -> Optional[str]:
        """Return the next query, or None for a key that needs no refresh."""
        if (
            key in (curses.KEY_LEFT, curses.KEY_RIGHT)
            and has_matches
            and self.rows[self.cursor].options
        ):
            self.select(1 if key == curses.KEY_RIGHT else -1)
            return query
        if key in ("\b", "\x7f", curses.KEY_BACKSPACE):
            return query[:-1]
        if isinstance(key, str) and key.isprintable():
            return query + key
        return None

    def search(self, screen: "curses.window") -> None:
        origin = self.cursor
        query = ""
        matches = [self.cursor]
        highlights: Dict[int, Set[int]] = {}
        index = 0
        while True:
            status = f"{index + 1}/{len(matches)}" if matches else "No match"
            layout = _draw(
                screen,
                self.rows,
                self.cursor,
                self.top,
                False,
                status if query.strip() else "Search",
                query=query,
                center=bool(query.strip() and matches),
                highlights=highlights,
                colors=self.colors,
            )
            self.top = layout.top
            key = screen.get_wch()
            if key == curses.KEY_MOUSE:
                clicked, scroll = _mouse(layout)
                if clicked is not None:
                    self.cursor = clicked
                    return
                if not scroll:
                    continue
                key = curses.KEY_DOWN if scroll > 0 else curses.KEY_UP
            if key in ("\x1b", "\n", "\r", curses.KEY_ENTER) or (
                key == "\t" and matches
            ):
                return
            if key in (curses.KEY_UP, curses.KEY_DOWN) and matches:
                index = (index + (-1 if key == curses.KEY_UP else 1)) % len(matches)
                self.cursor = matches[index]
                continue
            edited = self.handle_search_key(query, key, bool(matches))
            if edited is None:
                continue
            previous, query = query, edited
            origin = min(origin, len(self.rows) - 1)
            matches, highlights = (
                _matches(self.rows, query) if query.strip() else ([origin], {})
            )
            index = (
                matches.index(self.cursor)
                if query == previous and self.cursor in matches
                else 0
            )
            if matches:
                self.cursor = matches[index]

    def handle_key(self, screen: "curses.window", key: int, layout: _Layout) -> None:
        if key == ord("s"):
            self.save()
            self.saved = True
        elif key == curses.KEY_MOUSE:
            self.mouse(layout)
        elif key == ord("/"):
            self.search(screen)
        elif key in (curses.KEY_DOWN, curses.KEY_UP):
            self.move(1 if key == curses.KEY_DOWN else -1)
        elif key in (curses.KEY_NPAGE, curses.KEY_PPAGE):
            self.page(layout, 1 if key == curses.KEY_NPAGE else -1)
        elif key == ord("."):
            self.toggle_completed()
        elif (
            key in (curses.KEY_LEFT, curses.KEY_RIGHT)
            and self.rows[self.cursor].options
        ):
            self.select(1 if key == curses.KEY_RIGHT else -1)

    def run(self, screen: "curses.window") -> bool:
        if not self.plan:
            return False
        self.colors = _colors()
        with suppress(curses.error):
            curses.mousemask(
                curses.BUTTON1_PRESSED | curses.BUTTON4_PRESSED | _WHEEL_DOWN
            )
        while True:
            layout = _draw(
                screen,
                self.rows,
                self.cursor,
                self.top,
                self.saved,
                self.error,
                colors=self.colors,
                hide_completed=self.hide_completed,
            )
            self.top = layout.top
            if self.saved:
                screen.timeout(_SAVE_DURATION_MS)
            key = screen.getch()
            if self.saved:
                screen.timeout(-1)
                self.saved = False
            self.error = ""
            if key in (10, 13, curses.KEY_ENTER):
                for index, row in enumerate(self.rows):
                    if row.error:
                        self.cursor, self.error = index, row.error
                        break
                else:
                    return True
            elif key in (ord("q"), 27):
                return False
            else:
                self.handle_key(screen, key, layout)


def pick(
    screen: "curses.window",
    review: Callable[[], List[Row]],
    change: Callable[[int, int], None],
    save: Callable[[], None],
) -> bool:
    return _Picker(review, change, save).run(screen)
