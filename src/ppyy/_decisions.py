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
    # Older scripts qualified both tasks and actions with __main__.
    prefix = re.compile(r"^(rerun:)?__main__\.")
    return {
        prefix.sub(r"\1", key): prefix.sub(r"\1", value)
        for key, value in json.loads(path.read_text()).items()
    }


def save(path: Path, decisions: Dict[str, str]) -> None:
    path.parent.mkdir(mode=0o700, parents=True, exist_ok=True)
    with tempfile.NamedTemporaryFile(
        mode="w", dir=str(path.parent), delete=False
    ) as output:
        try:
            json.dump(decisions, output, indent=2)
            output.write("\n")
            output.close()
            os.replace(output.name, path)
        finally:
            with suppress(FileNotFoundError):
                Path(output.name).unlink()
