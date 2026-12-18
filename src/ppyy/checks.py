"""Build zero-argument predicates that check current state when called."""

import shutil
from pathlib import Path
from typing import Union

from ._setup import Predicate

_Path = Union[str, Path]


def command_exists(name: str) -> Predicate:
    """Return a predicate that checks the current PATH for an executable."""
    return lambda: shutil.which(name) is not None


def directory_exists(path: _Path) -> Predicate:
    """Return a live directory check for done_when."""
    return Path(path).is_dir


def file_exists(path: _Path) -> Predicate:
    """Return a live regular file check for done_when."""
    return Path(path).is_file
