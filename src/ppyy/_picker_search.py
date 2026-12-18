"""Rank picker rows and locate matching label characters."""

from operator import itemgetter
from typing import Dict, List, Set, Tuple

from ._picker_view import Row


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
