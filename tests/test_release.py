import subprocess
import sys
from pathlib import Path

import pytest
import yaml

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


def test_publish_order() -> None:
    workflow = SCRIPT.parent / "workflows" / "deploy-to-pypi.yml"
    jobs = yaml.safe_load(workflow.read_text())["jobs"]
    staging = jobs["publish-to-testpypi"]
    production = jobs["publish-to-pypi"]
    assert staging["needs"] == "build"
    assert staging["environment"]["name"] == "testpypi"
    upload = staging["steps"][-1]
    assert upload["with"]["repository-url"] == "https://test.pypi.org/legacy/"
    assert production["needs"] == "publish-to-testpypi"
    assert production["if"] == "vars.PYPI_PUBLISH_ENABLED == 'true'"
    assert production["environment"]["name"] == "pypi"
    assert production["steps"][0] == staging["steps"][0]
    assert production["steps"][-1] == {"uses": upload["uses"]}
