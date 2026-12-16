"""Private per-user, per-script decision file for interrupted runs."""

import hashlib
import json
import os
import sys
import tempfile
from pathlib import Path


def decision_path() -> Path:
    directory = Path(tempfile.gettempdir()) / f"ppyy-{os.getuid()}"
    directory.mkdir(mode=0o700, exist_ok=True)
    info = directory.lstat()
    if directory.is_symlink() or info.st_uid != os.getuid() or info.st_mode & 0o077:
        raise PermissionError(f"Unsafe decision directory: {directory}")
    script = os.path.realpath(sys.argv[0])
    return directory / (hashlib.sha256(os.fsencode(script)).hexdigest() + ".json")


def save(path: Path, decisions: dict[str, str]) -> None:
    path.parent.mkdir(mode=0o700, parents=True, exist_ok=True)
    with tempfile.NamedTemporaryFile(mode="w", dir=path.parent, delete=False) as output:
        try:
            json.dump(decisions, output)
            output.close()
            os.replace(output.name, path)
        finally:
            Path(output.name).unlink(missing_ok=True)
