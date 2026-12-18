"""Composable first-match edits. Strings are literal, compiled patterns use search."""

from typing import Callable, Optional, Pattern, Tuple, Union

Matcher = Union[str, Pattern[str]]
Patcher = Callable[[str], str]


def compose(*patchers: Patcher) -> Patcher:
    """Apply edits in order, passing each result to the next edit."""

    def apply(content: str) -> str:
        for patcher in patchers:
            content = patcher(content)
        return content

    return apply


def _search(marker: Matcher, content: str) -> Optional[Tuple[int, int]]:
    if isinstance(marker, str):
        start = content.find(marker)
        return None if start < 0 else (start, start + len(marker))
    match = marker.search(content)
    if match is None:
        return None
    if match.start() == match.end():
        raise ValueError(f"Zero-width match for {marker!r}")
    return match.span()


def _conditional(marker: Matcher, patcher: Patcher, *, present: bool) -> Patcher:
    if marker == "":
        raise ValueError("Marker must be nonempty")

    def apply(content: str) -> str:
        if (_search(marker, content) is not None) == present:
            return patcher(content)
        return content

    return apply


def if_contains(marker: Matcher, patcher: Patcher) -> Patcher:
    """Run patcher only when marker matches anywhere in the current text."""
    return _conditional(marker, patcher, present=True)


def if_not_contains(marker: Matcher, patcher: Patcher) -> Patcher:
    """Run patcher only when marker is absent from the current text."""
    return _conditional(marker, patcher, present=False)


def _inline(marker: Matcher, text: str, operation: str) -> Patcher:
    if marker == "" or (operation == "replace" and not text):
        raise ValueError("Marker and replacement must be nonempty")

    def apply(content: str) -> str:
        span = _search(marker, content)
        if span is None:
            if operation == "replace" and text in content:
                return content
            raise ValueError(f"Missing {marker!r}")
        start, end = span
        if operation == "before":
            if content.endswith(text, 0, start):
                return content
            end = start
        elif operation == "after":
            if content.startswith(text, end):
                return content
            start = end
        return content[:start] + text + content[end:]

    return apply


def _line(marker: Matcher, text: str, operation: str) -> Patcher:
    text = text.rstrip("\r\n")
    if marker == "" or (operation == "replace" and not text):
        raise ValueError("Marker and replacement must be nonempty")
    block = text.replace("\r\n", "\n").replace("\r", "\n").split("\n")

    def apply(content: str) -> str:
        lines = content.splitlines(keepends=True)
        bodies = [line.rstrip("\r\n") for line in lines]
        for i, body in enumerate(bodies):
            if _search(marker, body) is None:
                continue
            ending = lines[i][len(body) :]
            newline = ending or "\n"
            snippet = newline.join(block)
            if operation == "replace":
                lines[i] = snippet + ending
            elif operation == "before":
                if bodies[max(0, i - len(block)) : i] == block:
                    return content
                lines.insert(i, snippet + newline)
            else:
                if bodies[i + 1 : i + 1 + len(block)] == block:
                    return content
                if not ending:
                    lines[i] += newline
                lines.insert(i + 1, snippet + newline)
            return "".join(lines)

        if operation == "replace" and any(
            bodies[i : i + len(block)] == block for i in range(len(bodies))
        ):
            return content
        raise ValueError(f"Missing {marker!r}")

    return apply


def insert_line_before(marker: Matcher, text: str) -> Patcher:
    return _line(marker, text, "before")


def insert_line_after(marker: Matcher, text: str) -> Patcher:
    return _line(marker, text, "after")


def replace_line(marker: Matcher, text: str) -> Patcher:
    return _line(marker, text, "replace")


def insert_before(marker: Matcher, text: str) -> Patcher:
    return _inline(marker, text, "before")


def insert_after(marker: Matcher, text: str) -> Patcher:
    return _inline(marker, text, "after")


def replace_substr(marker: Matcher, text: str) -> Patcher:
    return _inline(marker, text, "replace")
