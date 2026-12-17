"""Private per-user, per-script decision file for interrupted runs."""

import hashlib
import json
import os
import re
import sys
import tempfile
from contextlib import suppress
from pathlib import Path
from typing import Dict

import yaml

_YAML = (".yaml", ".yml")


def decision_path() -> Path:
    directory = Path(tempfile.gettempdir()) / f"ppyy-{os.getuid()}"
    directory.mkdir(mode=0o700, exist_ok=True)
    info = directory.lstat()
    if directory.is_symlink() or info.st_uid != os.getuid() or info.st_mode & 0o077:
        raise PermissionError(f"Unsafe decision directory: {directory}")
    script = os.path.realpath(sys.argv[0])
    return directory / (hashlib.sha256(os.fsencode(script)).hexdigest() + ".json")


def load(path: Path) -> Dict[str, str]:
    if not path.exists():
        return {}
    text = path.read_text(encoding="utf-8")
    data = yaml.safe_load(text) if path.suffix.lower() in _YAML else json.loads(text)
    if data is None:
        return {}
    if not isinstance(data, dict) or not all(
        isinstance(key, str) and isinstance(value, str) for key, value in data.items()
    ):
        raise ValueError(f"Expected a mapping of task names to action names in {path}")
    # Older scripts qualified both tasks and actions with __main__.
    prefix = re.compile(r"^__main__\.")
    file_row = re.compile(r"^file:(?=.+ / )")
    choices: Dict[str, str] = {}
    for key, value in data.items():
        key = prefix.sub("", key)
        value = prefix.sub("", value)
        if key.startswith("rerun:"):
            continue
        # Old item actions repeated the row label without its file: prefix.
        label, _, action = value.rpartition(".")
        if " / " in label and key.endswith(label):
            value = action
        # Prefer a current selection if both formats occur in the same file.
        row = file_row.sub("", key)
        if row == key or row not in choices:
            choices[row] = value
    return choices


def save(path: Path, decisions: Dict[str, str]) -> None:
    path.parent.mkdir(mode=0o700, parents=True, exist_ok=True)
    with tempfile.NamedTemporaryFile(
        mode="w", encoding="utf-8", dir=str(path.parent), delete=False
    ) as output:
        try:
            if path.suffix.lower() in _YAML:
                yaml.safe_dump(decisions, output, sort_keys=False, allow_unicode=True)
            else:
                json.dump(decisions, output, indent=2)
                output.write("\n")
            output.close()
            os.replace(output.name, path)
        finally:
            with suppress(FileNotFoundError):
                Path(output.name).unlink()
