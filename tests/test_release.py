import subprocess
import sys
from pathlib import Path

import pytest

SCRIPT = Path(__file__).resolve().parents[1] / ".github" / "release_version.py"


@pytest.mark.parametrize(
    "tag, version",
    [
        ("v0.0.0", "0.0.0"),
        ("v0.0.0-a0", "0.0.0a0"),
        ("v12.3.40-b2", "12.3.40b2"),
        ("v1.2.3-rc10", "1.2.3rc10"),
        ("v1.2.3rc1", "1.2.3rc1"),
    ],
)
def test_release_version(tag: str, version: str) -> None:
    output = subprocess.check_output([sys.executable, str(SCRIPT), tag])
    assert output.decode() == f"SETUPTOOLS_SCM_PRETEND_VERSION_FOR_PPYY={version}\n"


@pytest.mark.parametrize(
    "tag",
    [
        "1.2.3",
        "v1.2",
        "v1x2x3",
        "v01.2.3",
        "v1.2.3-a",
        "v1.2.3-rc01",
        "v1.2.3-dev1",
        "v1.2.3+local",
        "v1.2.3\nOTHER=value",
    ],
)
def test_reject_invalid_tag(tag: str) -> None:
    result = subprocess.run(
        [sys.executable, str(SCRIPT), tag], check=False, stdout=subprocess.PIPE
    )
    assert result.returncode == 1
    assert result.stdout == b""
